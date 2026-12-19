"""Configured targets: selection by id, endpoint and key from the server config, seed and top_p, schema migration."""

import json
import os
import re
import threading
import traceback
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import duckdb
import httpx
import pytest
from fastapi.testclient import TestClient

from llm_reliability_analytics.analytics.comparison import eligibility, json_object
from llm_reliability_analytics.cli.llmrel import main
from llm_reliability_analytics.ingestion.config_loader import ConfigError, load_config, loaded_config
from llm_reliability_analytics.main import app
from llm_reliability_analytics.runner.client_factory import build_llm_client
from llm_reliability_analytics.runner.llm_client import LLMAuthenticationError
from llm_reliability_analytics.runner.ollama_client import OllamaLLMClient
from llm_reliability_analytics.storage.evaluation_job_repository import EvaluationJobCreate, get_evaluation_job
from llm_reliability_analytics.workflow.evaluation_jobs import create_job, duplicate_job, get_job, run_job

RAW = Path(__file__).resolve().parents[1] / "data" / "raw"
KEY = "sk-secret-value-123"


class FakeOpenAI:
    """A local OpenAI-compatible endpoint that records every chat-completions request."""

    def __init__(self) -> None:
        self.requests: list[dict] = []
        self.status = 200
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.requests.append({"path": self.path, "auth": self.headers.get("Authorization"), "body": body})
                reply = json.dumps({} if outer.status != 200 else {"choices": [{"message": {"content": "4"}, "finish_reason": "stop"}]}).encode()
                self.send_response(outer.status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(reply)))
                self.end_headers()
                self.wfile.write(reply)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}/v1"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def fake():
    server = FakeOpenAI()
    yield server
    server.server.shutdown()
    server.server.server_close()


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(tmp_path / "targets.duckdb"))
    monkeypatch.setenv("no_proxy", "127.0.0.1")


def write_config(tmp_path: Path, fake_url: str, *, defaults: dict | None = None, targets: list | None = None) -> Path:
    config = {
        "version": 1,
        "targets": targets or [
            {"id": "vllm", "provider": "openai_compatible", "model": "m", "model_version": "0.01",
             "base_url": fake_url, "api_key_env": "VLLM_KEY"},
            {"id": "mock", "provider": "mock", "model": "mock-baseline"},
        ],
        "defaults": {"repeat_count": 2, **(defaults or {})},
        "datasets": [{"id": "sample", "path": str(RAW / "sample_test_cases.jsonl"), "limit": 2}],
    }
    path = tmp_path / "llmrel.yaml"
    path.write_text(json.dumps(config))  # JSON is valid YAML
    return path


def use_config(monkeypatch, path: Path) -> None:
    monkeypatch.setenv("LLM_RELIABILITY_CONFIG", str(path))


def everything_stored(db: Path) -> str:
    conn = duckdb.connect(str(db), read_only=True)
    try:
        tables = [row[0] for row in conn.execute("SELECT table_name FROM information_schema.tables").fetchall()]
        return "".join(repr(conn.execute(f'SELECT * FROM "{table}"').fetchall()) for table in tables)
    finally:
        conn.close()


def test_cli_run_hits_the_configured_endpoint_with_key_seed_and_top_p(monkeypatch, tmp_path, fake):
    config = write_config(tmp_path, fake.url, defaults={"seed": 7, "top_p": 0.9})
    monkeypatch.setenv("VLLM_KEY", KEY)
    out, db = tmp_path / "run.json", tmp_path / "cli.duckdb"
    assert main(["run", "--config", str(config), "--target", "vllm", "--out", str(out), "--db", str(db)]) == 0

    assert len(fake.requests) == 4  # 2 cases x 2 repeats
    assert {request["path"] for request in fake.requests} == {"/v1/chat/completions"}
    assert {request["auth"] for request in fake.requests} == {f"Bearer {KEY}"}
    assert {request["body"]["top_p"] for request in fake.requests} == {0.9}
    assert {request["body"]["seed"] for request in fake.requests} == {7, 8}  # seed + attempt - 1
    document = json.loads(out.read_text())
    configuration = json_object(document["run"]["metadata"])["configuration"]
    assert (configuration["seed"], configuration["top_p"], configuration["target_id"]) == (7, 0.9, "vllm")
    assert document["job"]["model_name"] == "m" and document["job"]["model_version"] == "0.01"
    assert KEY not in out.read_text() and KEY not in everything_stored(db)


def test_payload_cannot_redirect_the_call_or_choose_provider_and_model(monkeypatch, tmp_path, fake):
    use_config(monkeypatch, write_config(tmp_path, fake.url))
    monkeypatch.setenv("VLLM_KEY", KEY)
    client = TestClient(app)
    created = client.post("/evaluation-jobs", json={
        "target_id": "vllm", "input_path": "sample_test_cases.jsonl", "limit": 1, "repeat_count": 1,
        "base_url": "http://127.0.0.1:9/v1", "api_key": "attacker-key", "provider": "mock", "model_name": "mock-baseline"})
    assert created.status_code == 201, created.text
    assert (created.json()["provider"], created.json()["model_name"]) == ("openai_compatible", "m")
    assert client.post(f"/evaluation-jobs/{created.json()['job_id']}/run?wait=true").status_code == 200
    assert [request["auth"] for request in fake.requests] == [f"Bearer {KEY}"]
    assert fake.requests[0]["body"]["seed"] == 42 and "top_p" not in fake.requests[0]["body"]


def test_missing_key_env_names_config_key_and_variable_and_cli_exits_4(monkeypatch, tmp_path, fake, capsys):
    config = write_config(tmp_path, fake.url)
    use_config(monkeypatch, config)
    monkeypatch.delenv("VLLM_KEY", raising=False)
    message = "targets.vllm.api_key_env: environment variable VLLM_KEY is not set"
    with pytest.raises(ValueError, match=message):
        create_job(EvaluationJobCreate(target_id="vllm", input_path="sample_test_cases.jsonl"))
    assert TestClient(app).post("/evaluation-jobs", json={"target_id": "vllm"}).status_code == 400
    assert main(["run", "--config", str(config), "--target", "vllm", "--out", str(tmp_path / "o.json"),
                 "--db", str(tmp_path / "cli.duckdb")]) == 4
    assert message in capsys.readouterr().err
    assert fake.requests == []


def test_run_fails_the_job_on_a_missing_key_or_removed_target_without_calling_the_server(monkeypatch, tmp_path, fake):
    config = write_config(tmp_path, fake.url)
    use_config(monkeypatch, config)
    monkeypatch.setenv("VLLM_KEY", KEY)
    payload = EvaluationJobCreate(target_id="vllm", input_path="sample_test_cases.jsonl", limit=1)
    keyless, removed = create_job(payload), create_job(payload)

    monkeypatch.delenv("VLLM_KEY")
    with pytest.raises(ValueError, match="VLLM_KEY is not set"):
        run_job(keyless.job_id)
    failed = get_job(keyless.job_id)
    assert failed.status == "failed" and "VLLM_KEY" in failed.failure_reason

    monkeypatch.setenv("VLLM_KEY", KEY)
    use_config(monkeypatch, write_config(tmp_path, fake.url, targets=[{"id": "mock", "provider": "mock", "model": "mock-baseline"}]))
    with pytest.raises(ValueError, match="Unknown target 'vllm'; available: mock"):
        run_job(removed.job_id)
    assert "Unknown target" in get_job(removed.job_id).failure_reason
    assert fake.requests == []
    assert KEY not in everything_stored(tmp_path / "targets.duckdb")


def test_config_mode_requires_a_known_target_and_options_list_only_safe_fields(monkeypatch, tmp_path, fake):
    use_config(monkeypatch, write_config(tmp_path, fake.url))
    monkeypatch.setenv("VLLM_KEY", KEY)
    client = TestClient(app)
    missing = client.post("/evaluation-jobs", json={"limit": 1})
    assert missing.status_code == 400 and "target_id is required" in missing.json()["detail"] and "vllm, mock" in missing.json()["detail"]
    unknown = client.post("/evaluation-jobs", json={"target_id": "nope", "limit": 1})
    assert unknown.status_code == 400 and "Unknown target 'nope'; available: vllm, mock" in unknown.json()["detail"]

    options = client.get("/evaluation-jobs/options")
    assert options.json()["targets"] == [
        {"id": "vllm", "provider": "openai_compatible", "model": "m", "model_version": "0.01"},
        {"id": "mock", "provider": "mock", "model": "mock-baseline", "model_version": ""}]
    assert fake.url not in options.text and "VLLM_KEY" not in options.text and KEY not in options.text


def test_without_a_config_target_id_is_rejected_and_options_have_no_targets(tmp_path):
    client = TestClient(app)
    rejected = client.post("/evaluation-jobs", json={"target_id": "vllm", "limit": 1})
    assert rejected.status_code == 400 and "needs a config file" in rejected.json()["detail"]
    assert client.get("/evaluation-jobs/options").json()["targets"] == []
    created = client.post("/evaluation-jobs", json={"limit": 1, "seed": 5, "top_p": 0.5})
    assert created.status_code == 201
    assert (created.json()["target_id"], created.json()["seed"], created.json()["top_p"]) == (None, 5, 0.5)


def test_duplicate_switches_target_only_in_config_mode(monkeypatch, tmp_path, fake):
    monkeypatch.setenv("VLLM_KEY", KEY)
    use_config(monkeypatch, write_config(tmp_path, fake.url))
    source = create_job(EvaluationJobCreate(target_id="mock", input_path="sample_test_cases.jsonl", limit=1, seed=9, top_p=0.8))
    copy = duplicate_job(source.job_id, target_id="vllm")
    assert (copy.target_id, copy.provider, copy.model_name, copy.model_version) == ("vllm", "openai_compatible", "m", "0.01")
    assert (copy.seed, copy.top_p, copy.dataset_sha256) == (9, 0.8, source.dataset_sha256)
    assert duplicate_job(copy.job_id).target_id == "vllm"  # retry keeps the target
    with pytest.raises(ValueError, match="target_id is required"):
        duplicate_job(source.job_id, provider="ollama", model_name="llama3.2:1b")
    with pytest.raises(ValueError, match="cannot be combined with target_id"):
        duplicate_job(source.job_id, provider="ollama", model_name="llama3.2:1b", target_id="vllm")
    with pytest.raises(ValueError, match="Unknown target 'x'"):
        duplicate_job(source.job_id, target_id="x")

    monkeypatch.delenv("LLM_RELIABILITY_CONFIG")
    with pytest.raises(ValueError, match="needs a config file"):
        duplicate_job(copy.job_id)
    swapped = duplicate_job(source.job_id, provider="ollama", model_name="llama3.2:1b")
    assert (swapped.target_id, swapped.provider, swapped.model_name) == (None, "ollama", "llama3.2:1b")
    with pytest.raises(ValueError, match="needs a config file"):
        duplicate_job(source.job_id, target_id="vllm")


@pytest.mark.parametrize(("target", "defaults", "key", "reason"), [
    ({"base_url": "http://user:pw@host/v1", "api_key_env": "K"}, {}, "targets.0.base_url", "must not embed credentials"),
    ({"base_url": "ftp://host/v1"}, {}, "targets.0.base_url", "must be an http(s) URL"),
    ({"base_url": "http://host:99999/v1"}, {}, "targets.0.base_url", "valid http(s) URL"),
    ({"api_key_env": "sk-literal-key"}, {}, "targets.0.api_key_env", "String should match pattern"),
    ({"api_key_env": "hf_LiteralKey123"}, {}, "targets.0.api_key_env", "String should match pattern"),
    ({"base_url": "http://host/v1?api_key=SECRETVALUE"}, {}, "targets.0.base_url", "plain URL"),
    ({"base_url": "http://host/v1#SECRETVALUE"}, {}, "targets.0.base_url", "plain URL"),
    ({"base_url": "http://host/v\t1"}, {}, "targets.0.base_url", "plain URL"),
    ({"base_url": "http://host/v\x7f1"}, {}, "targets.0.base_url", "plain URL"),
    ({}, {"top_p": 0}, "defaults.top_p", "greater than 0"),
    ({}, {"top_p": 1.5}, "defaults.top_p", "less than or equal to 1"),
])
def test_config_validation_names_file_line_and_key(tmp_path, target, defaults, key, reason):
    path = write_config(tmp_path, "http://x/v1", defaults=defaults,
                        targets=[{"id": "t", "provider": "openai_compatible", "model": "m", **target}])
    path.write_text(json.dumps(json.loads(path.read_text()), indent=1))
    with pytest.raises(ConfigError) as caught:
        load_config(path)
    assert re.search(rf"llmrel\.yaml:\d+: {re.escape(key)}: ", str(caught.value)) and reason in str(caught.value)
    for secret in ("user:pw", "sk-literal-key", "hf_LiteralKey123", "SECRETVALUE"):
        assert secret not in "".join(traceback.format_exception(caught.value))


@pytest.mark.parametrize("field", ["base_url", "api_key_env"])
def test_endpoint_keys_are_rejected_on_other_providers(tmp_path, field):
    path = write_config(tmp_path, "http://x/v1", targets=[{"id": "t", "provider": "mock", "model": "mock-baseline", field: "http://x/v1" if field == "base_url" else "K"}])
    with pytest.raises(ConfigError, match=f"targets.0.{field}: Value error, {field} is only valid for provider openai_compatible"):
        load_config(path)


def test_old_evaluation_jobs_table_opens_and_reads_seed_42(tmp_path):
    db = tmp_path / "targets.duckdb"
    conn = duckdb.connect(str(db))
    conn.execute("""CREATE TABLE evaluation_jobs (
        job_id TEXT PRIMARY KEY, status TEXT NOT NULL, input_path TEXT NOT NULL, provider TEXT NOT NULL,
        model_name TEXT NOT NULL, evaluation_mode TEXT NOT NULL, oracle_profile TEXT NOT NULL,
        temperature DOUBLE NOT NULL, max_output_tokens INTEGER NOT NULL, timeout_seconds DOUBLE NOT NULL,
        repeat_count INTEGER NOT NULL, created_at TIMESTAMPTZ, updated_at TIMESTAMPTZ, model_version TEXT)""")
    now = datetime.now(timezone.utc)
    conn.execute("INSERT INTO evaluation_jobs VALUES ('old','draft','x.jsonl','mock','mock-baseline','regression',"
                 "'default',0,128,30,1,?,?,'v1')", [now, now])
    conn.close()
    job = get_evaluation_job("old")
    assert (job.seed, job.top_p, job.target_id) == (42, None, None)


def _run(top_p=None, seed=42) -> dict:
    configuration = {"oracle_profile": "default", "timeout_seconds": 30, "seed": seed, "top_p": top_p}
    return {"status": "completed", "provider": "mock", "mode": "mock", "dataset_version": "v1", "evaluation_mode": "regression",
            "temperature": 0.0, "max_output_tokens": 128, "repeat_count": 1,
            "metadata": json.dumps({"dataset_sha256": "x", "configuration": configuration})}


def test_eligibility_flags_different_top_p_but_not_two_unset():
    def issues(first: dict, second: dict) -> list[str]:
        return eligibility({"a": first, "b": second}, {"a": [], "b": []})["issues"]

    assert "top_p" in issues(_run(0.9), _run(0.5))
    assert "top_p" in issues(_run(0.9), _run(None))
    assert "top_p" not in issues(_run(0.9), _run(0.9))
    old = {**_run(), "metadata": json.dumps({"dataset_sha256": "x", "configuration": {"oracle_profile": "default", "timeout_seconds": 30, "seed": 42}})}
    assert "top_p" not in issues(old, old) and "top_p" not in issues(old, _run())


def test_ollama_sends_top_p_only_when_set(monkeypatch):
    sent: list[dict] = []

    class StubClient:
        def __init__(self, **kwargs):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def post(self, path, json):
            sent.append(json)
            return httpx.Response(200, json={"response": "ok"})

    monkeypatch.setattr("llm_reliability_analytics.runner.ollama_client.httpx.Client", StubClient)
    OllamaLLMClient(model_name="m", top_p=0.8).generate_with_metadata("p", seed=1)
    OllamaLLMClient(model_name="m").generate_with_metadata("p", seed=1)
    assert sent[0]["options"]["top_p"] == 0.8 and "top_p" not in sent[1]["options"]


def test_serve_validates_the_config_and_exports_its_path(monkeypatch, tmp_path, fake, capsys):
    started = []
    monkeypatch.setattr("uvicorn.run", lambda *args, **kwargs: started.append(os.environ.get("LLM_RELIABILITY_CONFIG")))
    bad = tmp_path / "bad.yaml"
    bad.write_text("version: 2\n")
    assert main(["serve", "--config", str(bad)]) == 4 and started == []
    assert "bad.yaml:1: version" in capsys.readouterr().err
    good = write_config(tmp_path, fake.url)
    assert main(["serve", "--config", str(good)]) == 0
    assert started == [str(good.resolve())]


def test_resolve_endpoint_sends_no_key_to_a_configured_host_and_the_global_key_to_the_global_endpoint(monkeypatch, tmp_path, fake):
    monkeypatch.setenv("LLM_RELIABILITY_OPENAI_API_KEY", "global-key")
    own_host = {"id": "own", "provider": "openai_compatible", "model": "m", "base_url": fake.url}
    global_host = {"id": "glob", "provider": "openai_compatible", "model": "m"}
    use_config(monkeypatch, write_config(tmp_path, fake.url, targets=[own_host, global_host]))
    monkeypatch.setenv("LLM_RELIABILITY_OPENAI_BASE_URL", fake.url)
    for target_id in ("own", "glob"):
        job = create_job(EvaluationJobCreate(target_id=target_id, input_path="sample_test_cases.jsonl", limit=1, repeat_count=1))
        run_job(job.job_id)
    assert [request["auth"] for request in fake.requests] == [None, "Bearer global-key"]


@pytest.mark.parametrize(("value", "message"), [("  ", "VLLM_KEY is not set"), ("abc\ndef", "must hold a printable ASCII key")])
def test_a_blank_or_non_printable_key_is_rejected_without_echoing_it(monkeypatch, tmp_path, fake, value, message):
    use_config(monkeypatch, write_config(tmp_path, fake.url))
    monkeypatch.setenv("VLLM_KEY", value)
    with pytest.raises(ValueError, match=message) as caught:
        create_job(EvaluationJobCreate(target_id="vllm", input_path="sample_test_cases.jsonl", limit=1))
    assert "abc" not in str(caught.value)


def test_a_401_fails_the_job_naming_the_target_variable_and_never_echoes_the_key(monkeypatch, tmp_path, fake):
    use_config(monkeypatch, write_config(tmp_path, fake.url))
    monkeypatch.setenv("VLLM_KEY", KEY)
    fake.status = 401
    job = create_job(EvaluationJobCreate(target_id="vllm", input_path="sample_test_cases.jsonl", limit=1))
    with pytest.raises(LLMAuthenticationError) as caught:
        run_job(job.job_id)
    assert [request["auth"] for request in fake.requests] == [f"Bearer {KEY}"]
    failed = get_job(job.job_id)
    assert failed.status == "failed" and "set VLLM_KEY (targets.vllm.api_key_env)" in failed.failure_reason
    assert KEY not in "".join(traceback.format_exception(caught.value)) + failed.failure_reason
    assert KEY not in everything_stored(tmp_path / "targets.duckdb")


def test_with_a_config_loaded_target_less_jobs_cannot_be_duplicated_retried_or_run(monkeypatch, tmp_path, fake):
    old = create_job(EvaluationJobCreate(input_path="sample_test_cases.jsonl", limit=1))
    use_config(monkeypatch, write_config(tmp_path, fake.url))
    client = TestClient(app)
    for route in ("duplicate", "retry"):
        refused = client.post(f"/evaluation-jobs/{old.job_id}/{route}", json={})
        assert refused.status_code == 400 and "target_id is required" in refused.json()["detail"]
    with pytest.raises(ValueError, match="target_id is required"):
        run_job(old.job_id)
    assert "target_id is required" in get_job(old.job_id).failure_reason and fake.requests == []


def test_without_a_config_target_jobs_cannot_be_duplicated_or_run(monkeypatch, tmp_path, fake):
    use_config(monkeypatch, write_config(tmp_path, fake.url))
    monkeypatch.setenv("VLLM_KEY", KEY)
    job = create_job(EvaluationJobCreate(target_id="vllm", input_path="sample_test_cases.jsonl", limit=1))
    monkeypatch.delenv("LLM_RELIABILITY_CONFIG")
    with pytest.raises(ValueError, match="needs a config file"):
        duplicate_job(job.job_id)
    with pytest.raises(ValueError, match="needs a config file"):
        run_job(job.job_id)
    assert "needs a config file" in get_job(job.job_id).failure_reason and fake.requests == []


def test_duplicate_and_retry_through_the_api_keep_or_switch_the_target(monkeypatch, tmp_path, fake):
    use_config(monkeypatch, write_config(tmp_path, fake.url))
    monkeypatch.setenv("VLLM_KEY", KEY)
    client = TestClient(app)
    source = client.post("/evaluation-jobs", json={"target_id": "mock", "input_path": "sample_test_cases.jsonl", "limit": 1}).json()
    switched = client.post(f"/evaluation-jobs/{source['job_id']}/duplicate", json={"target_id": "vllm"})
    assert switched.status_code == 201 and (switched.json()["target_id"], switched.json()["model_name"]) == ("vllm", "m")
    retried = client.post(f"/evaluation-jobs/{switched.json()['job_id']}/retry", json={})
    assert retried.status_code == 201 and retried.json()["target_id"] == "vllm"


def test_a_kept_target_is_revalidated_when_duplicating(monkeypatch, tmp_path, fake):
    use_config(monkeypatch, write_config(tmp_path, fake.url))
    monkeypatch.setenv("VLLM_KEY", KEY)
    job = create_job(EvaluationJobCreate(target_id="vllm", input_path="sample_test_cases.jsonl", limit=1))
    monkeypatch.delenv("VLLM_KEY")
    with pytest.raises(ValueError, match="VLLM_KEY is not set"):
        duplicate_job(job.job_id)


@pytest.mark.parametrize("change", [{"model": "m2"}, {"provider": "mock", "model": "mock-baseline", "base_url": None, "api_key_env": None}])
def test_running_a_job_whose_target_changed_fails_without_calling_the_server(monkeypatch, tmp_path, fake, change):
    monkeypatch.setenv("VLLM_KEY", KEY)
    use_config(monkeypatch, write_config(tmp_path, fake.url))
    job = create_job(EvaluationJobCreate(target_id="vllm", input_path="sample_test_cases.jsonl", limit=1))
    target = {"id": "vllm", "provider": "openai_compatible", "model": "m", "base_url": fake.url, "api_key_env": "VLLM_KEY"}
    use_config(monkeypatch, write_config(tmp_path, fake.url, targets=[{**target, **change}]))
    with pytest.raises(ValueError, match="is now .* create a new job"):
        run_job(job.job_id)
    failed = get_job(job.job_id)
    assert failed.status == "failed" and "Target 'vllm' is now" in failed.failure_reason and "openai_compatible/m" in failed.failure_reason
    assert fake.requests == []


def test_config_defaults_fill_every_job_and_the_payload_wins(monkeypatch, tmp_path, fake):
    defaults = {"temperature": 0.3, "max_tokens": 64, "repeat_count": 3, "timeout": 20, "seed": 7, "top_p": 0.9}
    use_config(monkeypatch, write_config(tmp_path, fake.url, defaults=defaults))
    monkeypatch.setenv("VLLM_KEY", KEY)
    client = TestClient(app)
    fields = ("temperature", "max_output_tokens", "repeat_count", "timeout_seconds", "seed", "top_p")
    created = client.post("/evaluation-jobs", json={"target_id": "vllm", "input_path": "sample_test_cases.jsonl"}).json()
    assert tuple(created[name] for name in fields) == (0.3, 64, 3, 20, 7, 0.9)
    own = client.post("/evaluation-jobs", json={"target_id": "vllm", "input_path": "sample_test_cases.jsonl",
                                                "temperature": 0.5, "seed": 3, "repeat_count": 1}).json()
    assert tuple(own[name] for name in fields) == (0.5, 64, 1, 20, 3, 0.9)
    copy = client.post(f"/evaluation-jobs/{own['job_id']}/duplicate", json={"target_id": "mock"}).json()
    assert tuple(copy[name] for name in fields) == (0.5, 64, 1, 20, 3, 0.9)

    options = client.get("/evaluation-jobs/options")
    assert options.json()["defaults"] == {"temperature": 0.3, "max_output_tokens": 64, "repeat_count": 3,
                                          "timeout_seconds": 20.0, "seed": 7, "top_p": 0.9}
    assert fake.url not in options.text and "VLLM_KEY" not in options.text


def test_options_defaults_are_null_without_a_config():
    assert TestClient(app).get("/evaluation-jobs/options").json()["defaults"] is None


def test_an_invalid_config_makes_options_503_without_leaking_the_rejected_value(monkeypatch, tmp_path, fake):
    path = write_config(tmp_path, fake.url)
    use_config(monkeypatch, path)
    client = TestClient(app)
    assert client.get("/evaluation-jobs/options").status_code == 200
    document = json.loads(path.read_text())
    document["targets"][0]["base_url"] = "https://svc:PASSWORD@host/v1"
    document["targets"][1]["api_key_env"] = "sk-literal"
    path.write_text(json.dumps(document, indent=1))
    response = client.get("/evaluation-jobs/options")
    assert response.status_code == 503 and re.search(r"llmrel\.yaml:\d+: targets\.0\.base_url: ", response.json()["detail"])
    with pytest.raises(ConfigError) as caught:
        loaded_config()
    for text in (response.text, "".join(traceback.format_exception(caught.value))):
        assert "PASSWORD" not in text and "sk-literal" not in text


def test_a_yaml_syntax_error_on_a_secret_line_does_not_reach_the_exception_chain(tmp_path):
    path = tmp_path / "llmrel.yaml"
    path.write_text('version: 1\ntargets:\n  - id: t\n    base_url: "https://svc:PASSWORD@host/v1\n')
    with pytest.raises(ConfigError, match=r"llmrel\.yaml:\d+: invalid YAML") as caught:
        load_config(path)
    assert "PASSWORD" not in "".join(traceback.format_exception(caught.value))


def test_a_plain_copy_of_a_job_whose_target_changed_is_refused_and_target_id_moves_it(monkeypatch, tmp_path, fake):
    monkeypatch.setenv("VLLM_KEY", KEY)
    use_config(monkeypatch, write_config(tmp_path, fake.url))
    job = create_job(EvaluationJobCreate(target_id="vllm", input_path="sample_test_cases.jsonl", limit=1))
    changed = {"id": "vllm", "provider": "openai_compatible", "model": "m2", "model_version": "0.02",
               "base_url": fake.url, "api_key_env": "VLLM_KEY"}
    use_config(monkeypatch, write_config(tmp_path, fake.url, targets=[changed]))
    with pytest.raises(ValueError, match="is now openai_compatible/m2.*pass target_id"):
        duplicate_job(job.job_id)
    retried = TestClient(app).post(f"/evaluation-jobs/{job.job_id}/retry", json={})
    assert retried.status_code == 400 and "pass target_id" in retried.json()["detail"]
    moved = duplicate_job(job.job_id, target_id="vllm")
    assert (moved.model_name, moved.model_version, moved.dataset_sha256) == ("m2", "0.02", job.dataset_sha256)


def test_build_llm_client_passes_top_p_and_a_payload_model_version_beats_the_target(monkeypatch, tmp_path, fake):
    assert build_llm_client(provider="ollama", run_mode="real_local", model_name="m", top_p=0.8).top_p == 0.8
    use_config(monkeypatch, write_config(tmp_path, fake.url))
    monkeypatch.setenv("VLLM_KEY", KEY)
    job = create_job(EvaluationJobCreate(target_id="vllm", input_path="sample_test_cases.jsonl", limit=1, model_version="9.9"))
    assert job.model_version == "9.9"
