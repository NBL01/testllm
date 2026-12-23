"""Model fingerprint: probes per server kind, failures recorded and never fatal, stored in the run metadata."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import duckdb
import pytest
from fastapi.testclient import TestClient

from llm_reliability_analytics.main import app
from llm_reliability_analytics.models.config import TargetConfig
from llm_reliability_analytics.runner.client_factory import build_llm_client
from llm_reliability_analytics.runner.fingerprint import probe_fingerprint
from llm_reliability_analytics.runner.ollama_client import OllamaLLMClient
from llm_reliability_analytics.runner.openai_compatible_client import OpenAICompatibleClient
from llm_reliability_analytics.storage.duckdb_store import create_test_run, store_run_fingerprint
from llm_reliability_analytics.storage.evaluation_job_repository import EvaluationJobCreate
from llm_reliability_analytics.workflow.evaluation_jobs import create_job, get_job, run_job
from support import RAW, isolated, use_config  # noqa: F401 - isolated is an autouse fixture

KEY = "sk-probe-secret-42"
TAGS = {"models": [{"name": "m:latest", "digest": "baf6a787fdff0000", "details": {"quantization_level": "Q8_0"}}]}


class FakeServer:
    """GET answers from `routes` (path -> (status, body)); POST answers one chat completion."""

    def __init__(self) -> None:
        self.routes: dict[str, tuple[int, object]] = {}
        self.gets: list[tuple[str, str | None]] = []
        self.post_status = 200
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def reply(self, status, body):
                data = body.encode() if isinstance(body, str) else json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):  # noqa: N802
                outer.gets.append((self.path, self.headers.get("Authorization")))
                self.reply(*outer.routes.get(self.path, (404, {})))

            def do_POST(self):  # noqa: N802
                self.rfile.read(int(self.headers["Content-Length"]))
                self.reply(outer.post_status, {"model": "served-m", "choices": [{"message": {"content": "4"}}]})

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.root = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def fake():
    server = FakeServer()
    yield server
    server.server.shutdown()
    server.server.server_close()


def openai_probe(fake):
    client = OpenAICompatibleClient(model_name="m", base_url=f"{fake.root}/v1", api_key=KEY)
    return probe_fingerprint(client, None)


def models(owned_by: str, **extra) -> tuple[int, object]:
    return 200, {"data": [{"id": "other", "owned_by": owned_by, "root": "wrong"}, {"id": "m", "owned_by": owned_by, **extra}]}


def test_vllm(fake):
    fake.routes = {"/v1/models": models("vllm", root="org/Model", max_model_len=8192), "/version": (200, {"version": "0.9.1"})}
    assert openai_probe(fake) == {"server_kind": "vllm", "server_version": "0.9.1", "model_root": "org/Model",
                                  "context_len": 8192, "model_as_sent": "m", "weak": False}
    assert {auth for _, auth in fake.gets} == {f"Bearer {KEY}"}


def test_llamacpp(fake):
    props = {"build_info": "b4000-" + "x" * 300, "model_path": "/models/m.gguf", "default_generation_settings": {"n_ctx": 4096}}
    fake.routes = {"/v1/models": models("llamacpp"), "/props": (200, props)}
    result = openai_probe(fake)
    assert result["server_kind"] == "llamacpp" and result["weak"] is False
    assert (result["model_root"], result["context_len"], len(result["server_version"])) == ("/models/m.gguf", 4096, 200)


def test_ollama_behind_the_openai_api_and_natively(fake):
    fake.routes = {"/v1/models": models("library"), "/api/version": (200, {"version": "0.17.4"}), "/api/tags": (200, TAGS)}
    expected = {"server_kind": "ollama", "server_version": "0.17.4", "digest": "baf6a787fdff0000", "quantization": "Q8_0",
                "model_as_sent": "m", "weak": False}
    assert openai_probe(fake) == expected
    assert probe_fingerprint(OllamaLLMClient(model_name="m", base_url=fake.root), None) == expected


@pytest.mark.parametrize(("routes", "kind", "errors"), [
    ({"/v1/models": models("vllm")}, "vllm", ["/version: HTTP 404"]),
    ({"/v1/models": models("llamacpp"), "/props": (302, {})}, "llamacpp", ["/props: HTTP 302"]),
    ({"/v1/models": models("library"), "/api/version": (200, []), "/api/tags": (200, "not json")}, "ollama",
     ["/api/version: unexpected response", "/api/tags: JSONDecodeError"]),
    ({"/v1/models": models("library"), "/api/version": (200, {"version": 5}), "/api/tags": (200, {"models": [1, {}]})}, "ollama",
     ["/api/version: unexpected response", "/api/tags: model not listed"]),
    ({"/v1/models": models("someone")}, "unknown", None),
    ({"/v1/models": (200, {"data": "x"})}, "unknown", ["/models: unexpected response"]),
    ({}, "unknown", ["/models: HTTP 404"]),
])
def test_only_the_model_list_or_broken_probes_are_weak(fake, routes, kind, errors):
    fake.routes = routes
    result = openai_probe(fake)
    assert (result["server_kind"], result["weak"], result.get("probe_errors")) == (kind, True, errors)
    assert result.get("owned_by") == ("someone" if routes.get("/v1/models") == models("someone") else None)


def test_no_connection_and_a_server_echoing_the_key(fake):
    dead = probe_fingerprint(OpenAICompatibleClient(model_name="m", base_url="http://127.0.0.1:1/v1", api_key=KEY), None)
    assert dead == {"server_kind": "unknown", "model_as_sent": "m", "weak": True, "probe_errors": ["/models: ConnectError"]}
    fake.routes = {"/v1/models": models(f"owner {KEY}")}
    assert openai_probe(fake)["owned_by"] == "owner [redacted]"


def test_mock_has_none_and_http_is_never_probed(fake):
    assert probe_fingerprint(build_llm_client("mock", "mock", "mock-baseline"), None) is None

    def fingerprint(body, **fields):
        target = TargetConfig.model_validate({"id": "rag", "provider": "http", "model": "m", **fields, "http": {
            "url": f"{fake.root}/ask", "body": body, "response": {"output": "a"}}})
        return probe_fingerprint(build_llm_client("http", "real_api", "m", target=target), target)

    first = fingerprint({"q": "{{prompt}}"})
    assert (first["server_kind"], first["weak"], first["model_as_sent"]) == ("http", True, "m")
    assert len(first["target_sha256"]) == 64 and fake.gets == []
    assert fingerprint({"q": "{{prompt}}"}, model_version="0.02", id="other")["target_sha256"] == first["target_sha256"]
    assert fingerprint({"question": "{{prompt}}"})["target_sha256"] != first["target_sha256"]


def configure(monkeypatch, tmp_path, fake) -> None:
    config = tmp_path / "llmrel.yaml"
    config.write_text(json.dumps({
        "version": 1,
        "targets": [{"id": "vllm", "provider": "openai_compatible", "model": "m", "base_url": f"{fake.root}/v1"}],
        "datasets": [{"id": "sample", "path": str(RAW / "sample_test_cases.jsonl")}]}))
    use_config(monkeypatch, config)


def stored(tmp_path: Path) -> tuple[str, dict, list]:
    conn = duckdb.connect(str(tmp_path / "targets.duckdb"), read_only=True)
    try:
        status, metadata = conn.execute("SELECT status, metadata FROM test_runs").fetchone()
        results = conn.execute("SELECT target_result_json FROM test_results").fetchall()
    finally:
        conn.close()
    return status, json.loads(metadata), results


def new_job():
    return create_job(EvaluationJobCreate(target_id="vllm", input_path="sample_test_cases.jsonl", limit=2))


def test_a_run_stores_it_beside_the_untouched_metadata(monkeypatch, tmp_path, fake):
    configure(monkeypatch, tmp_path, fake)
    fake.routes = {"/v1/models": models("vllm"), "/version": (200, {"version": "0.9.1"})}
    job = new_job()
    run_job(job.job_id)
    status, metadata, results = stored(tmp_path)
    assert status == "completed"
    fingerprint = metadata.pop("fingerprint")
    assert (fingerprint["server_kind"], fingerprint["server_version"], fingerprint["response_model"]) == ("vllm", "0.9.1", "served-m")
    assert metadata == {"job_id": job.job_id, "dataset_sha256": job.dataset_sha256,
                        "configuration": metadata["configuration"], "dataset_snapshot": job.dataset_snapshot}
    assert metadata["configuration"]["top_p"] is None and "top_p" in metadata["configuration"]
    assert [json.loads(stored_result) for (stored_result,) in results] == [
        {"metadata": {"usage": None, "finish_reason": None, "tries": 1}}] * 2

    api = TestClient(app)
    assert api.get(f"/evaluation-jobs/{job.job_id}").json()["fingerprint"] == fingerprint
    assert api.get("/evaluation-jobs").json()["items"][0]["fingerprint"] is None


def test_a_failed_run_keeps_it_and_a_dead_probe_does_not_fail_a_run(monkeypatch, tmp_path, fake):
    configure(monkeypatch, tmp_path, fake)
    fake.post_status = 401
    job = new_job()
    with pytest.raises(Exception, match="rejected credentials"):
        run_job(job.job_id)
    status, metadata, _ = stored(tmp_path)
    assert (status, get_job(job.job_id).status) == ("failed", "failed")
    assert metadata["fingerprint"]["probe_errors"] == ["/models: HTTP 404"]


def test_storing_keeps_null_values():
    run = create_test_run(name="n", model_name="m", metadata={"a": None, "nested": {"b": None}, "s": "ж"})
    store_run_fingerprint(run.id, {"weak": True})
    from llm_reliability_analytics.storage.db import get_connection
    conn = get_connection()
    try:
        metadata = json.loads(conn.execute("SELECT metadata FROM test_runs WHERE id = ?", [run.id]).fetchone()[0])
    finally:
        conn.close()
    assert metadata == {"a": None, "nested": {"b": None}, "s": "ж", "fingerprint": {"weak": True}}
