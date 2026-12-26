"""Settings of a job: which ones exist, what reaches the model, what is saved, and what a comparison says changed."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from llm_reliability_analytics.ingestion.config_loader import ConfigError, load_config
from llm_reliability_analytics.main import app
from llm_reliability_analytics.models.config import TargetConfig
from llm_reliability_analytics.runner.client_factory import build_llm_client
from llm_reliability_analytics.runner.fingerprint import probe_fingerprint
from llm_reliability_analytics.runner.ollama_client import OllamaLLMClient
from llm_reliability_analytics.storage.evaluation_job_repository import EvaluationJobCreate
from llm_reliability_analytics.workflow.evaluation_jobs import create_job, duplicate_job, get_job, get_run_evidence, retry_job, run_job
from support import RAW, isolated, use_config  # noqa: F401 - isolated is an autouse fixture

SAMPLE = str(RAW / "sample_test_cases.jsonl")


@pytest.fixture
def fake():
    """Answers as Ollama, as an OpenAI-compatible server and as a plain JSON API; keeps every request body."""
    bodies: list[dict] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            bodies.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            reply = json.dumps({"response": "4", "answer": "4", "choices": [{"message": {"content": "4"}}]}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(reply)))
            self.end_headers()
            self.wfile.write(reply)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
    server.bodies, server.url = bodies, f"http://127.0.0.1:{server.server_port}"
    yield server
    server.shutdown()
    server.server_close()


def model_target(url: str, **extra) -> dict:
    return {"id": "vllm", "provider": "openai_compatible", "model": "m", "base_url": f"{url}/v1", **extra}


def http_target(url: str, body: dict, settings: dict) -> dict:
    return {"id": "rag", "provider": "http", "model": "rag", "settings": settings,
            "http": {"url": f"{url}/ask", "body": body, "response": {"output": "answer"}}}


def write(monkeypatch, tmp_path, *targets: dict) -> None:
    path = tmp_path / "llmrel.yaml"
    path.write_text(json.dumps({"version": 1, "targets": list(targets), "datasets": [{"id": "d", "path": SAMPLE}]}))
    use_config(monkeypatch, path)


def job(target_id: str | None = None, **fields):
    return create_job(EvaluationJobCreate(input_path=SAMPLE, limit=1, target_id=target_id, **fields))


def test_a_model_server_gets_the_system_prompt_only_when_there_is_one(fake):
    for prompt in ("Be brief.", ""):
        OllamaLLMClient(model_name="m", base_url=fake.url, system_prompt=prompt).generate("hi")
    assert fake.bodies[0]["system"] == "Be brief." and "system" not in fake.bodies[1]


def test_a_job_uses_the_targets_setting_or_its_own_and_saves_what_was_sent(monkeypatch, tmp_path, fake):
    write(monkeypatch, tmp_path, model_target(fake.url, settings={"system_prompt": "Default."}))
    for given, sent in (({}, "Default."), ({"system_prompt": "Mine."}, "Mine."), ({"system_prompt": ""}, "")):
        done = run_job(job("vllm", settings=given).job_id).job
        messages = fake.bodies[-1]["messages"]
        assert [item["content"] for item in messages if item["role"] == "system"] == [sent] * bool(sent)
        assert messages[-1]["role"] == "user" and get_job(done.job_id).settings == {"system_prompt": sent}
        run, _ = get_run_evidence(done.linked_run_id)
        assert json.loads(run["metadata"])["configuration"]["settings"] == {"system_prompt": sent}


def test_extra_fields_reach_a_model_server_and_change_the_definition_hash(monkeypatch, tmp_path, fake):
    write(monkeypatch, tmp_path, model_target(fake.url, extra_body={"params": {"tools": "off"}}) | {"base_url": f"{fake.url}/v1/chat/completions"})
    run_job(job("vllm").job_id)
    assert fake.bodies[-1]["params"] == {"tools": "off"} and fake.bodies[-1]["model"] == "m"
    hashes = [probe_fingerprint(build_llm_client("openai_compatible", "real_api", "m", target=target), target)["target_sha256"]
              for target in (TargetConfig.model_validate(model_target(fake.url, **extra)) for extra in ({}, {"extra_body": {}}, {"extra_body": {"a": 1}}))]
    assert hashes[0] == hashes[1] != hashes[2]
    hashes = [probe_fingerprint(build_llm_client("http", "real_api", "rag", target=target), target)["target_sha256"] for target in
              (TargetConfig.model_validate(http_target(fake.url, {"q": "{{prompt}}"}, {}) | {"http": {"url": f"{fake.url}/ask", "body": {"q": "{{prompt}}"},
               "response": {"output": "answer", **extra}}}) for extra in ({}, {"missing_is_empty": False}, {"missing_is_empty": True}))]
    assert hashes[0] == hashes[1] != hashes[2]


def test_a_setting_may_take_the_name_of_a_built_in_slot(monkeypatch, tmp_path, fake):
    write(monkeypatch, tmp_path, http_target(fake.url, {"q": "{{prompt}}", "session": "{{session_id}}", "t": "{{temperature}}"}, {"session_id": "fixed"}))
    run_job(job("rag", temperature=0.5).job_id)
    assert (fake.bodies[-1]["session"], fake.bodies[-1]["t"]) == ("fixed", 0.5)


def test_http_settings_fill_their_slots_and_keep_their_type(monkeypatch, tmp_path, fake):
    body = {"q": "{{prompt}}", "top_k": "{{top_k}}", "rerank": "{{rerank}}", "note": "k={{top_k}} {{style}}"}
    write(monkeypatch, tmp_path, http_target(fake.url, body, {"top_k": 5, "rerank": True, "style": "short"}))
    run_job(job("rag", settings={"top_k": 9, "style": "{{prompt}}"}).job_id)
    sent = fake.bodies[-1]
    assert (sent["top_k"], sent["rerank"], sent["note"]) == (9, True, "k=9 {{prompt}}")  # a value is data, never a template


def test_a_python_function_gets_the_settings_in_its_options(monkeypatch, tmp_path):
    (tmp_path / "settings_adapter.py").write_text("def answer(prompt, options): return str(options['settings'])\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    target = TargetConfig.model_validate({"id": "a", "provider": "python", "model": "a", "settings": {"depth": 2},
                                          "python": {"callable": "settings_adapter:answer", "path": str(tmp_path)}})
    assert build_llm_client("python", "real_api", "a", target=target, settings={"depth": 3}).generate("p") == "{'depth': 3}"


@pytest.mark.parametrize(("target", "message"), [
    ({"provider": "mock", "model": "mock-baseline", "settings": {"system_prompt": "x"}}, "settings: Value error, provider mock takes no settings"),
    ({"provider": "ollama", "model": "m", "settings": {"top_k": 1}}, "settings: Value error, unknown setting top_k; available: system_prompt"),
    ({"provider": "ollama", "model": "m", "settings": {"system_prompt": 5}}, "settings: Value error, setting system_prompt must be text"),
    (http_target("http://h", {"q": "{{prompt}}"}, {"top_k": 1}), "http: Value error, body: setting top_k has no {{top_k}} slot"),
    (http_target("http://h", {"q": "{{prompt}} {{top_k}}"}, {}), "http: Value error, body: unknown slot {{top_k}}"),
    ({"provider": "openai_compatible", "model": "m", "extra_body": {"seed": 1, "a": 2}}, "extra_body: Value error, seed is sent by the tester itself"),
    ({"provider": "ollama", "model": "m", "extra_body": {"a": 2}}, "extra_body: Value error, extra_body is only valid for provider openai_compatible"),
    (http_target("http://h", {"q": "{{prompt}}"}, {"seed": 1}), "settings: Value error, seed comes from the test case"),
    (http_target("http://h", {"q": "{{prompt}} {{when}}"}, {"when": None}), "settings.when: Value error, must be text, a number, or true or false"),
])
def test_a_setting_that_cannot_work_is_a_config_error(tmp_path, target, message):
    path = tmp_path / "llmrel.yaml"
    path.write_text(json.dumps({"version": 1, "targets": [{"id": "t", **target}], "datasets": [{"id": "d", "path": SAMPLE}]}, indent=1))
    with pytest.raises(ConfigError) as caught:
        load_config(path)
    assert f"targets.0.{message}" in str(caught.value) and len(str(caught.value).splitlines()) == 1


def test_a_job_may_set_only_what_its_target_accepts(monkeypatch, tmp_path, fake):
    client = TestClient(app)
    request = {"input_path": SAMPLE, "limit": 1}
    for body, reason in ((request | {"settings": {"system_prompt": "x"}}, "unknown setting system_prompt; available: none"),
                         (request | {"provider": "ollama", "model_name": "m", "settings": {"system_prompt": True}}, "must be text")):
        refused = client.post("/evaluation-jobs", json=body)
        assert refused.status_code == 400 and reason in refused.json()["detail"]
    write(monkeypatch, tmp_path, http_target(fake.url, {"q": "{{prompt}} {{top_k}}"}, {"top_k": 5}))
    assert client.post("/evaluation-jobs", json=request | {"target_id": "rag", "settings": {"url": "http://evil"}}).status_code == 400
    options = client.get("/evaluation-jobs/options").json()
    assert options["targets"][0]["settings"] == {"top_k": 5}
    assert options["settings_by_provider"]["ollama"] == {"system_prompt": ""} and options["settings_by_provider"]["mock"] == {}


def test_the_connection_check_sends_the_edited_settings(monkeypatch, tmp_path, fake):
    write(monkeypatch, tmp_path, model_target(fake.url))
    checked = TestClient(app).post("/targets/vllm/check", json={"settings": {"system_prompt": "Try me."}})
    assert checked.json()["ok"] and fake.bodies[-1]["messages"][0] == {"role": "system", "content": "Try me."}


def test_a_copy_keeps_the_settings_changes_some_or_takes_those_of_the_new_target(monkeypatch, tmp_path, fake):
    write(monkeypatch, tmp_path, http_target(fake.url, {"q": "{{prompt}} {{a}} {{b}}"}, {"a": 1, "b": 1}),
          model_target(fake.url, settings={"system_prompt": "Theirs."}))
    source = job("rag", settings={"a": 7}).job_id
    assert duplicate_job(source).settings == retry_job(source).settings == {"a": 7, "b": 1}
    assert duplicate_job(source, settings={"b": 9}).settings == {"a": 7, "b": 9}
    assert duplicate_job(source, target_id="vllm").settings == {"system_prompt": "Theirs."}


def test_without_a_config_a_copy_on_another_model_keeps_the_system_prompt():
    source = job(provider="ollama", model_name="m", settings={"system_prompt": "Mine."}).job_id
    assert duplicate_job(source, model_name="n").settings == {"system_prompt": "Mine."}
    assert duplicate_job(source, provider="openai_compatible", model_name="n").settings == {"system_prompt": "Mine."}
    assert duplicate_job(source, provider="mock", model_name="mock-baseline").settings == {}


def test_a_job_whose_target_got_other_slots_fails_before_any_request(monkeypatch, tmp_path, fake):
    write(monkeypatch, tmp_path, http_target(fake.url, {"q": "{{prompt}} {{a}}"}, {"a": 1}))
    draft = job("rag")
    write(monkeypatch, tmp_path, http_target(fake.url, {"q": "{{prompt}} {{b}}"}, {"b": 1}))
    with pytest.raises(ValueError, match=r"slots \['b'\], but the job has the settings \['a'\]"):
        run_job(draft.job_id)
    assert not fake.bodies


def test_a_study_compares_two_variants_of_one_target_and_each_needs_a_label(monkeypatch, tmp_path, fake):
    write(monkeypatch, tmp_path, model_target(fake.url))
    client = TestClient(app)
    first, second = ({"target_id": "vllm", "model_version": label, "settings": {"system_prompt": label}} for label in ("short", "long"))
    created = client.post("/studies", json={"input_path": SAMPLE, "candidates": [first, second]})
    assert created.status_code == 201, created.text
    jobs = [get_job(item["job_id"]) for item in created.json()["jobs"]]
    assert [(item.model_version, item.settings["system_prompt"]) for item in jobs] == [("short", "short"), ("long", "long")]
    same = client.post("/studies", json={"input_path": SAMPLE, "candidates": [first, second | {"model_version": "short"}]})
    assert same.status_code == 400 and "its own label" in same.json()["detail"]


def test_a_comparison_names_what_changed_and_settings_never_block_it(monkeypatch, tmp_path, fake):
    write(monkeypatch, tmp_path, model_target(fake.url))
    before = run_job(job("vllm").job_id).job
    after = run_job(duplicate_job(before.job_id, model_version="v2", settings={"system_prompt": "New."}).job_id).job
    client = TestClient(app)

    def differences(first, second):
        compared = client.post("/internal/metrics/compare", json={"run_ids": [first.linked_run_id, second.linked_run_id]})
        assert compared.status_code == 200, compared.text
        return {item["name"]: (item["baseline"], item["candidate"]) for item in compared.json()["differences"]}

    assert differences(before, after) == {"model_version": ("n/a", "v2"), "settings.system_prompt": ("", "New.")}
    assert differences(before, run_job(duplicate_job(before.job_id).job_id).job) == {}
    write(monkeypatch, tmp_path, model_target(f"{fake.url}/moved"))
    assert set(differences(before, run_job(duplicate_job(before.job_id).job_id).job)) == {"target_sha256"}


def test_the_definition_hash_does_not_cover_settings_because_they_are_saved_themselves(fake):
    hashes = {probe_fingerprint(build_llm_client("http", "real_api", "rag", target=target, settings=target.settings), target)["target_sha256"]
              for target in (TargetConfig.model_validate(http_target(fake.url, {"q": "{{prompt}} {{a}}"}, {"a": value})) for value in (1, 2))}
    assert len(hashes) == 1
