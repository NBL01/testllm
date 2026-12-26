"""The `http` target: request template, extraction, errors, secrecy, storage and TLS, against a local fake server."""

import base64
import json
import re
import shutil
import socket
import ssl
import subprocess
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import duckdb
import httpx
import pytest
from fastapi.testclient import TestClient

from llm_reliability_analytics.analytics.comparison import eligibility
from llm_reliability_analytics.cli.llmrel import main
from llm_reliability_analytics.ingestion.config_loader import ConfigError, load_config
from llm_reliability_analytics.main import app
from llm_reliability_analytics.models.config import TargetConfig
from llm_reliability_analytics.models import domain
from llm_reliability_analytics.runner import http_target, resend
from llm_reliability_analytics.runner.client_factory import build_llm_client
from llm_reliability_analytics.runner.http_target import build_http_client
from llm_reliability_analytics.runner.llm_client import (
    LLMAuthenticationError,
    LLMConnectionError,
    LLMModelNotFoundError,
    LLMRequestError,
    LLMServiceUnavailableError,
)
from llm_reliability_analytics.storage.db import initialize_schema
from llm_reliability_analytics.storage.duckdb_store import insert_batch_results
from llm_reliability_analytics.storage.evaluation_job_repository import EvaluationJobCreate
from llm_reliability_analytics.storage.trace_repository import fetch_traces_page
from llm_reliability_analytics.workflow.evaluation_jobs import create_job, get_job, run_job
from support import RAW, everything_stored, isolated, use_config  # noqa: F401 - isolated is an autouse fixture

TOKEN = "tok-SECRET-123"
OK = {"answer": "4", "chunks": ["alpha", "beta"]}
AUTHS = {
    "bearer": ({"type": "bearer", "token_env": "RAG_TOKEN"}, {"RAG_TOKEN": TOKEN}),
    "api_key": ({"type": "api_key", "header": "X-Service-Id", "token_env": "RAG_TOKEN"}, {"RAG_TOKEN": TOKEN}),
    "basic": ({"type": "basic", "username_env": "RAG_USER", "password_env": "RAG_PASSWORD"},
              {"RAG_USER": "alice", "RAG_PASSWORD": "pw-SECRET-789"}),
}


class FakeTarget:
    """A local JSON endpoint: queued (status, body) replies, then `default`; records every request."""

    def __init__(self, tls: ssl.SSLContext | None = None) -> None:
        self.requests: list[dict] = []
        self.replies: list[tuple[int, object]] = []
        self.default: tuple[int, object] = (200, OK)
        self.echo = False
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def handle_any(self):
                text = self.rfile.read(int(self.headers["Content-Length"])).decode()
                headers = {name.lower(): value for name, value in self.headers.items()}
                outer.requests.append({"method": self.command, "path": self.path, "headers": headers, "body": json.loads(text)})
                status, body = outer.replies.pop(0) if outer.replies else outer.default
                if outer.echo:
                    body = {"answer": "ok", "echo": headers}
                data = body.encode() if isinstance(body, str) else json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "text/plain" if isinstance(body, str) else "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_POST = do_PUT = do_PATCH = handle_any  # noqa: N815

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        if tls is not None:
            self.server.socket = tls.wrap_socket(self.server.socket, server_side=True)
        self.url = f"{'https' if tls else 'http'}://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture(autouse=True)
def secrets_env(monkeypatch):
    for _, values in AUTHS.values():
        for name, value in values.items():
            monkeypatch.setenv(name, value)


@pytest.fixture
def fake():
    server = FakeTarget()
    yield server
    server.close()


@pytest.fixture
def sleeps(monkeypatch):
    slept: list[float] = []
    monkeypatch.setattr(resend, "BACKOFF_SECONDS", 1.0)
    monkeypatch.setattr(resend, "time", SimpleNamespace(sleep=slept.append))
    return slept


def http_section(url: str, auth: str | None = "bearer", **overrides) -> dict:
    section = {"url": f"{url}/ask", "headers": {"X-Tenant": "support"},
               "body": {"question": "{{prompt}}", "top_k": 5, "seed": "{{seed}}"},
               "response": {"output": "answer", "contexts": "chunks"}, **overrides}
    if auth:
        section["auth"] = AUTHS[auth][0]
    return section


def write_config(tmp_path: Path, url: str, auth: str | None = "bearer", defaults: dict | None = None, **overrides) -> Path:
    config = {
        "version": 1,
        "targets": [{"id": "rag", "provider": "http", "model": "support-rag", "model_version": "0.01",
                     "http": http_section(url, auth, **overrides)},
                    {"id": "mock", "provider": "mock", "model": "mock-baseline"}],
        "defaults": {"repeat_count": 2, "timeout": 5, **(defaults or {})},
        "datasets": [{"id": "sample", "path": str(RAW / "sample_test_cases.jsonl"), "limit": 2}],
    }
    path = tmp_path / "llmrel.yaml"
    path.write_text(json.dumps(config, indent=1))  # JSON is valid YAML
    return path


def setup(monkeypatch, tmp_path, url: str, auth: str | None = "bearer", **kwargs) -> Path:
    config = write_config(tmp_path, url, auth, **kwargs)
    use_config(monkeypatch, config)
    return config


def client_for(url: str, auth: str | None = "bearer", **overrides):
    target = TargetConfig.model_validate({"id": "rag", "provider": "http", "model": "m", "http": http_section(url, auth, **overrides)})
    return build_http_client(target, timeout_seconds=5.0)


def new_job(limit: int = 2, **kwargs):
    return create_job(EvaluationJobCreate(target_id="rag", input_path="sample_test_cases.jsonl", limit=limit, **kwargs))


def traces(job_id: str, *, target_result: bool = True) -> list[dict]:
    response = TestClient(app).get(f"/evaluation-jobs/{job_id}/traces",
                                   params={"only_failed": False, "include_target_result": target_result})
    assert response.status_code == 200, response.text
    return response.json()["items"]


def query(tmp_path: Path, sql: str) -> list[tuple]:
    conn = duckdb.connect(str(tmp_path / "targets.duckdb"), read_only=True)
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


def test_a_job_runs_through_the_target_and_stores_the_raw_body_and_contexts(monkeypatch, tmp_path, fake):
    config = setup(monkeypatch, tmp_path, fake.url)
    job = new_job()
    assert (job.provider, job.model_name, job.model_version, job.target_id) == ("http", "support-rag", "0.01", "rag")
    run_job(job.job_id)

    assert len(fake.requests) == 4  # 2 cases x 2 repeats
    assert {request["path"] for request in fake.requests} == {"/ask"}
    assert {request["body"]["seed"] for request in fake.requests} == {42, 43}
    assert all(type(request["body"]["seed"]) is int and request["body"]["top_k"] == 5 for request in fake.requests)
    assert {request["body"]["question"] for request in fake.requests} == {
        "Return ONLY the final integer for 2 + 2. No words.", "Return ONLY the final integer for 15 * 6. No words."}
    assert {request["headers"]["x-tenant"] for request in fake.requests} == {"support"}
    assert {request["headers"]["authorization"] for request in fake.requests} == {f"Bearer {TOKEN}"}
    assert query(tmp_path, "SELECT provider, mode FROM test_runs") == [("http", "real_api")]

    items = traces(job.job_id)
    assert len(items) == 4
    assert {json.dumps(item["target_result"], sort_keys=True) for item in items} == {json.dumps(
        {"raw": json.dumps(OK), "contexts": OK["chunks"], "metadata": {"status_code": 200, "tries": 1}}, sort_keys=True)}
    assert all("target_result" not in item for item in traces(job.job_id, target_result=False))

    out, db = tmp_path / "run.json", tmp_path / "cli.duckdb"
    assert main(["run", "--config", str(config), "--target", "rag", "--out", str(out), "--db", str(db)]) == 0
    assert "target_result_json" not in out.read_text() and '"raw"' not in out.read_text()
    assert TOKEN not in out.read_text() + everything_stored(db) + everything_stored(tmp_path / "targets.duckdb")


def test_the_prompt_arrives_verbatim_and_the_seed_only_where_the_template_has_a_slot(fake):
    prompt = 'Say "hi"\nnow {{seed}} \\ ж'
    client_for(fake.url).generate_with_metadata(prompt, seed=7)
    client_for(fake.url, body={"question": "{{prompt}}", "tag": "s={{seed}}"}).generate_with_metadata("p", seed=7)
    client_for(fake.url, body={"question": "{{prompt}}"}).generate_with_metadata("p", seed=7)
    client_for(fake.url, body={"question": "{{prompt}}", "seed": "{{seed}}"}).generate_with_metadata("p")
    assert fake.requests[0]["body"] == {"question": prompt, "top_k": 5, "seed": 7}
    assert fake.requests[1]["body"] == {"question": "p", "tag": "s=7"}
    assert fake.requests[2]["body"] == {"question": "p"}
    assert fake.requests[3]["body"] == {"question": "p", "seed": None}


def test_every_attempt_gets_its_own_conversation_and_a_resend_keeps_it(monkeypatch, tmp_path, fake, sleeps):
    setup(monkeypatch, tmp_path, fake.url, body={"question": "{{prompt}}", "session": "test-{{session_id}}"})
    fake.replies = [(503, {})]
    run_job(new_job().job_id)
    sessions = [request["body"]["session"] for request in fake.requests]
    assert sessions[0] == sessions[1] and len(set(sessions)) == 4  # 2 cases x 2 repeats, the first one sent twice


def test_the_jobs_temperature_and_length_reach_only_a_body_that_asks_for_them(monkeypatch, tmp_path, fake):
    setup(monkeypatch, tmp_path, fake.url, body={"question": "{{prompt}}", "options": {"temperature": "{{temperature}}", "max": "{{max_tokens}}"}})
    assert TestClient(app).get("/evaluation-jobs/options").json()["targets"][0]["not_sent"] == []
    run_job(new_job(limit=1, temperature=0.3, max_output_tokens=77).job_id)
    assert fake.requests[0]["body"]["options"] == {"temperature": 0.3, "max": 77}


def test_a_shape_mismatch_is_a_per_attempt_error_that_stores_the_body_and_completes_the_job(monkeypatch, tmp_path, fake):
    setup(monkeypatch, tmp_path, fake.url)
    fake.default = (200, {"result": "4", "status": "ok"})
    job = new_job(limit=1)
    assert run_job(job.job_id).job.status == "completed"
    items = traces(job.job_id)
    assert len(items) == 2 and {item["error_type"] for item in items} == {"LLMRequestError"}
    for item in items:
        assert "expected an object with key 'answer' at $, received an object with keys result, status" in item["explanation"]
        assert "response.output path 'answer'" in item["explanation"] and '{"result": "4"' in item["explanation"]
        assert json.loads(item["target_result"]["raw"]) == fake.default[1]
        assert item["target_result"]["metadata"] == {"status_code": 200, "tries": 1}


@pytest.mark.parametrize(("value", "text"), [(0, "0"), ("", ""), (False, "false"), (["a"], '["a"]'), ({"a": 1}, '{"a":1}'), (0.5, "0.5")])
def test_falsy_and_non_string_outputs_are_kept(fake, value, text):
    fake.default = (200, {"answer": value, "chunks": []})
    generation = client_for(fake.url).generate_with_metadata("p", seed=1)
    assert generation.text == text and generation.contexts == []


def test_a_zero_output_is_scored_and_empty_contexts_are_stored(monkeypatch, tmp_path, fake):
    setup(monkeypatch, tmp_path, fake.url)
    fake.default = (200, {"answer": 0, "chunks": []})
    job = new_job(limit=1)
    run_job(job.job_id)
    for item in traces(job.job_id):
        assert (item["raw_output"], item["error_type"], item["is_correct"]) == ("0", "wrong_answer", False)
        assert item["target_result"]["contexts"] == []


def test_a_null_output_is_a_mismatch(fake):
    fake.default = (200, {"answer": None})
    with pytest.raises(LLMRequestError, match=r"expected a value at \$\.answer, received null"):
        client_for(fake.url).generate_with_metadata("p")


def test_a_401_fails_the_job_after_one_request_naming_the_variable_and_never_echoing_the_key(monkeypatch, tmp_path, fake):
    setup(monkeypatch, tmp_path, fake.url)
    fake.default = (401, {"error": "bad key"})
    job = new_job()
    with pytest.raises(LLMAuthenticationError) as caught:
        run_job(job.job_id)
    assert len(fake.requests) == 1
    failed = get_job(job.job_id)
    assert failed.status == "failed" and "RAG_TOKEN (targets.rag.http.auth.token_env)" in failed.failure_reason
    assert TOKEN not in "".join(traceback.format_exception(caught.value)) + failed.failure_reason
    assert TOKEN not in everything_stored(tmp_path / "targets.duckdb")


def test_a_500_is_one_request_per_attempt_and_the_run_completes(monkeypatch, tmp_path, fake, sleeps):
    setup(monkeypatch, tmp_path, fake.url)
    fake.default = (500, {"error": "boom"})
    job = new_job()
    assert run_job(job.job_id).job.status == "completed"
    assert len(fake.requests) == 4 and sleeps == []
    assert "expected HTTP 2xx, received HTTP 500" in traces(job.job_id)[0]["explanation"]


def test_a_503_is_re_sent_twice_with_backoff_and_then_fails_the_attempt(fake, sleeps):
    fake.default = (503, {"error": "busy"})
    with pytest.raises(LLMServiceUnavailableError, match="received HTTP 503 after 3 tries") as caught:
        client_for(fake.url).generate_with_metadata("p")
    assert len(fake.requests) == 3 and sleeps == [1.0, 2.0]
    assert caught.value.generation.metadata == {"status_code": 503, "tries": 3}


def test_a_transient_failure_that_recovers_succeeds_with_the_try_count(fake, sleeps):
    fake.replies = [(503, {}), (429, {})]
    generation = client_for(fake.url).generate_with_metadata("p")
    assert generation.text == "4" and generation.metadata == {"status_code": 200, "tries": 3}
    assert sleeps == [1.0, 2.0]


def test_a_404_fails_the_job_after_one_request_unless_validate_status_lists_it(monkeypatch, tmp_path, fake):
    setup(monkeypatch, tmp_path, fake.url)
    fake.default = (404, OK)
    job = new_job()
    with pytest.raises(LLMModelNotFoundError, match="HTTP 404 .*targets.rag.http.url"):
        run_job(job.job_id)
    assert len(fake.requests) == 1 and get_job(job.job_id).status == "failed"
    assert client_for(fake.url, validate_status=[200, 404]).generate_with_metadata("p").text == "4"
    with pytest.raises(LLMRequestError, match="expected HTTP 200, 404, received HTTP 201"):
        fake.default = (201, OK)
        client_for(fake.url, validate_status=[200, 404]).generate_with_metadata("p")


def test_a_closed_port_is_tried_three_times_and_fails_the_job(monkeypatch, tmp_path, sleeps):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{probe.getsockname()[1]}"
    setup(monkeypatch, tmp_path, url)
    job = new_job()
    with pytest.raises(LLMConnectionError, match="not reachable at .*ConnectError.*NO_PROXY"):
        run_job(job.job_id)
    assert sleeps == [1.0, 2.0] and get_job(job.job_id).status == "failed"


@pytest.mark.parametrize(("error", "fatal"), [(httpx.ReadTimeout, False), (httpx.ConnectTimeout, True)])
def test_timeouts_are_never_re_sent(monkeypatch, tmp_path, fake, sleeps, error, fatal):
    setup(monkeypatch, tmp_path, fake.url)
    calls = []

    class Stub:
        def __init__(self, **kwargs):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def request(self, *args, **kwargs):
            calls.append(1)
            raise error("slow")

    monkeypatch.setattr(http_target.httpx, "Client", Stub)
    job = new_job()
    if fatal:
        with pytest.raises(LLMConnectionError, match="no connection to"):
            run_job(job.job_id)
        assert len(calls) == 1 and get_job(job.job_id).status == "failed"
    else:
        assert run_job(job.job_id).job.status == "completed"
        assert len(calls) == 4 and sleeps == []


def test_the_payload_cannot_redirect_the_call_and_provider_http_needs_a_config(monkeypatch, tmp_path, fake):
    decoy = FakeTarget()
    try:
        setup(monkeypatch, tmp_path, fake.url)
        client = TestClient(app)
        created = client.post("/evaluation-jobs", json={
            "target_id": "rag", "input_path": "sample_test_cases.jsonl", "limit": 1, "repeat_count": 1,
            "url": f"{decoy.url}/ask", "http": {"url": f"{decoy.url}/ask"}, "headers": {"X-Evil": "1"},
            "base_url": decoy.url, "api_key": "attacker-key", "provider": "mock", "model_name": "mock-baseline"})
        assert created.status_code == 201, created.text
        assert (created.json()["provider"], created.json()["model_name"]) == ("http", "support-rag")
        assert client.post(f"/evaluation-jobs/{created.json()['job_id']}/run?wait=true").status_code == 200
        assert len(fake.requests) == 1 and decoy.requests == []
        assert "x-evil" not in fake.requests[0]["headers"]

        monkeypatch.delenv("LLM_RELIABILITY_CONFIG")
        refused = client.post("/evaluation-jobs", json={"provider": "http", "model_name": "x", "limit": 1})
        assert refused.status_code == 400 and "only available through a configured target" in refused.json()["detail"]
        source = client.post("/evaluation-jobs", json={"limit": 1}).json()
        duplicated = client.post(f"/evaluation-jobs/{source['job_id']}/duplicate", json={"provider": "http", "model_name": "x"})
        assert duplicated.status_code == 400 and "only available through a configured target" in duplicated.json()["detail"]
    finally:
        decoy.close()


def test_options_list_the_target_by_safe_fields_only(monkeypatch, tmp_path, fake):
    setup(monkeypatch, tmp_path, fake.url)
    options = TestClient(app).get("/evaluation-jobs/options")
    assert options.json()["targets"][0] == {"id": "rag", "provider": "http", "model": "support-rag", "model_version": "0.01", "settings": {},
                                            "not_sent": ["temperature", "max_output_tokens"]}
    assert "http" not in options.json()["providers"]
    for hidden in (fake.url, "RAG_TOKEN", TOKEN, "X-Tenant", "/ask"):
        assert hidden not in options.text


@pytest.mark.parametrize(("auth", "missing"), [("bearer", "RAG_TOKEN"), ("api_key", "RAG_TOKEN"), ("basic", "RAG_USER")])
def test_a_missing_secret_rejects_job_creation_and_a_later_removal_fails_the_run(monkeypatch, tmp_path, fake, capsys, auth, missing):
    config = setup(monkeypatch, tmp_path, fake.url, auth)
    job = new_job()
    monkeypatch.delenv(missing)
    field = "username_env" if auth == "basic" else "token_env"
    message = f"targets.rag.http.auth.{field}: environment variable {missing} is not set"
    with pytest.raises(ValueError, match=message):
        new_job()
    assert TestClient(app).post("/evaluation-jobs", json={"target_id": "rag"}).status_code == 400
    with pytest.raises(ValueError, match=message):
        run_job(job.job_id)
    assert get_job(job.job_id).status == "failed" and fake.requests == []
    assert main(["run", "--config", str(config), "--target", "rag", "--out", str(tmp_path / "o.json"), "--db", str(tmp_path / "c.duckdb")]) == 4
    assert message in capsys.readouterr().err and fake.requests == []


def test_api_key_sends_its_header_and_basic_sends_the_base64_pair(fake):
    client_for(fake.url, "api_key").generate_with_metadata("p")
    assert fake.requests[0]["headers"]["x-service-id"] == TOKEN and "authorization" not in fake.requests[0]["headers"]
    client_for(fake.url, "basic").generate_with_metadata("p")
    assert fake.requests[1]["headers"]["authorization"] == "Basic " + base64.b64encode(b"alice:pw-SECRET-789").decode()
    client_for(fake.url, None).generate_with_metadata("p")
    assert "authorization" not in fake.requests[2]["headers"]


@pytest.mark.parametrize("status", [200, 500])
@pytest.mark.parametrize("auth", ["bearer", "api_key", "basic"])
def test_a_server_that_echoes_its_request_headers_cannot_leak_the_secret(monkeypatch, tmp_path, fake, auth, status):
    config = setup(monkeypatch, tmp_path, fake.url, auth)
    fake.echo, fake.default = True, (status, None)
    out, db = tmp_path / "run.json", tmp_path / "cli.duckdb"
    assert main(["run", "--config", str(config), "--target", "rag", "--out", str(out), "--db", str(db)]) == 0
    job_id = json.loads(out.read_text())["job"]["job_id"]
    secrets = list(AUTHS[auth][1].values())[-1:] + [base64.b64encode(b"alice:pw-SECRET-789").decode()] * (auth == "basic")
    everything = out.read_text() + everything_stored(db) + TestClient(app).get(
        f"/evaluation-jobs/{job_id}/traces", params={"only_failed": False, "include_target_result": True}).text
    for secret in secrets:
        assert secret not in everything and secret not in repr(client_for(fake.url, auth))
    assert "[redacted]" in everything and len(fake.requests) == 4


def test_a_success_body_is_scrubbed_before_extraction(fake):
    fake.default = (200, {"answer": f"your key is {TOKEN}", "chunks": [TOKEN]})
    generation = client_for(fake.url).generate_with_metadata("p")
    assert generation.text == "your key is [redacted]" and generation.contexts == ["[redacted]"] and TOKEN not in generation.raw


@pytest.mark.parametrize(("mutation", "key", "reason", "secret"), [
    ({"auth": {"type": "bearer", "token_env": "sk-LITERAL"}}, "targets.0.http.auth.token_env", "String should match pattern", "sk-LITERAL"),
    ({"response": {"output": "a..b"}}, "targets.0.http.response.output", "must be a path of dotted keys", None),
    ({"transformResponse": "return 1"}, "targets.0.http.transformResponse", "Extra inputs are not permitted", "return 1"),
    ({"timeout": 5}, "targets.0.http.timeout", "Extra inputs are not permitted", None),
    ({"url": "https://svc:PASSWORD@host/ask"}, "targets.0.http.url", "must not embed credentials", "PASSWORD"),
    ({"url": "https://host/ask?api_key=SECRETQ"}, "targets.0.http.url", "plain URL", "SECRETQ"),
    ({"headers": {"Authorization": "Bearer BEARERVALUE"}}, "targets.0.http.headers", "looks like a credential", "BEARERVALUE"),
    ({"headers": {"X-Api-Key": "KEYVALUE"}}, "targets.0.http.headers", "looks like a credential", "KEYVALUE"),
    ({"headers": {"X-Note": "café"}}, "targets.0.http.headers", "printable ASCII", None),
    ({"body": {"question": "no slot"}}, "targets.0.http.body", "must contain a {{prompt}} slot", None),
    ({"body": {"question": "{{prompt}} {{user}}"}}, "targets.0.http", "body: unknown slot {{user}}; it needs a default under settings. "
     "Built in: {{max_tokens}}, {{prompt}}, {{seed}}, {{session_id}}, {{temperature}}", None),
    ({"url": "http://host/{{session_id}}/ask"}, "targets.0.http.url", "must be a fixed address; slots work only in http.body", None),
    ({"ca_bundle": "certs/ca.pem"}, "targets.0.http.ca_bundle", "must be an absolute path", None),
    ({"client_key": "/etc/client.key"}, "targets.0.http", "client_key needs client_cert", None),
    ({"auth": {"type": "bearer", "token_env": "T", "header": "X-A"}}, "targets.0.http.auth", "type bearer takes exactly: token_env", None),
    ({"auth": {"type": "basic", "username_env": "U"}}, "targets.0.http.auth", "type basic takes exactly: password_env, username_env", None),
    ({"auth": {"type": "api_key", "header": "X-Svc", "token_env": "T"}, "headers": {"x-svc": "1"}}, "targets.0.http", "is set by http.auth", None),
    ({"method": "GET"}, "targets.0.http.method", "Input should be 'POST', 'PUT' or 'PATCH'", None),
    ({"validate_status": []}, "targets.0.http.validate_status", "at least 1 item", None),
    ({"validate_status": [99]}, "targets.0.http.validate_status.0", "greater than or equal to 100", None),
])
def test_config_rejections_name_file_line_and_key_without_echoing_the_value(tmp_path, mutation, key, reason, secret):
    document = {"version": 1, "targets": [{"id": "rag", "provider": "http", "model": "m", "http": {**http_section("http://h"), **mutation}}],
                "datasets": [{"id": "d", "path": "d.jsonl"}]}
    path = tmp_path / "llmrel.yaml"
    path.write_text(json.dumps(document, indent=1))
    with pytest.raises(ConfigError) as caught:
        load_config(path)
    assert re.search(rf"llmrel\.yaml:\d+: {re.escape(key)}: ", str(caught.value)) and reason in str(caught.value)
    if secret:
        assert secret not in "".join(traceback.format_exception(caught.value))


@pytest.mark.parametrize(("target", "key", "reason"), [
    ({"provider": "http", "model": "m"}, "targets.0.http", "required for provider http"),
    ({"provider": "mock", "model": "mock-baseline", "http": "x"}, "targets.0.http", "Input should be a valid dictionary"),
])
def test_the_http_block_belongs_to_provider_http(tmp_path, target, key, reason):
    path = tmp_path / "llmrel.yaml"
    path.write_text(json.dumps({"version": 1, "targets": [{"id": "t", **target}], "datasets": [{"id": "d", "path": "d.jsonl"}]}))
    with pytest.raises(ConfigError, match=rf"{key}: .*{reason}"):
        load_config(path)
    path.write_text(json.dumps({"version": 1, "targets": [{"id": "t", "provider": "mock", "model": "mock-baseline",
                                                           "http": http_section("http://h")}], "datasets": [{"id": "d", "path": "d.jsonl"}]}))
    with pytest.raises(ConfigError, match="targets.0.http: Value error, http is only valid for provider http"):
        load_config(path)


def test_a_date_in_the_body_is_rejected_and_a_numeric_header_must_be_quoted(tmp_path):
    base = "version: 1\ntargets:\n  - id: t\n    provider: http\n    model: m\n    http:\n      url: http://h/ask\n      response: {output: a}\n"
    datasets = "datasets: [{id: d, path: d.jsonl}]\n"
    path = tmp_path / "llmrel.yaml"
    path.write_text(base + "      body: {q: '{{prompt}}', when: 2024-01-01}\n" + datasets)
    with pytest.raises(ConfigError, match=r"llmrel\.yaml:\d+: targets\.0\.http\.body: .*must hold only JSON values"):
        load_config(path)
    path.write_text(base + "      body: {q: '{{prompt}}'}\n      headers: {X-Version: 2}\n" + datasets)
    with pytest.raises(ConfigError, match=r"targets\.0\.http\.headers\.X-Version: Input should be a valid string"):
        load_config(path)


@pytest.mark.parametrize(("path", "body", "text"), [
    ("answer", {"answer": " hi "}, "hi"),
    ("$.data.answer", {"data": {"answer": "x"}}, "x"),
    ("choices[0].message.content", {"choices": [{"message": {"content": "c"}}]}, "c"),
    ("[0].text", [{"text": "t"}], "t"),
    ("$", {"a": 1}, '{"a":1}'),
    ("[*].text", [{"text": "Hello."}, {"image": "x.png"}, {"text": "Bye."}], "Hello.\nBye."),
    ("messages[*].content[0]", {"messages": [{"content": ["a"]}, {"content": ["b"]}]}, "a\nb"),
    ("[*].text", [], ""),
])
def test_response_paths_resolve(fake, path, body, text):
    fake.default = (200, body)
    assert client_for(fake.url, response={"output": path}).generate_with_metadata("p").text == text


@pytest.mark.parametrize(("path", "body", "message"), [
    ("answer", {"result": 1, "status": "ok"}, "response.output path 'answer': expected an object with key 'answer' at $, received an object with keys result, status"),
    ("items[2].text", {"items": [{"text": "a"}]}, "response.output path 'items[2].text': expected an array with index 2 at $.items, received an array of 1 items"),
    ("a.b", {"a": "x"}, "expected an object with key 'b' at $.a, received a string"),
    ("answer", {"answer": None}, "response.output path 'answer': expected a value at $.answer, received null"),
    ("a[0]", {"a": {"k": 1}}, "expected an array with index 0 at $.a, received an object with keys k"),
    ("answer", [], "expected an object with key 'answer' at $, received an array of 0 items"),
    ("[*].text", [{"image": "x"}], "response.output path '[*].text': expected an object with key 'text' at $[0], received an object with keys image"),
    ("a[*]", {"a": "x"}, "expected an array at $.a, received a string"),
])
def test_response_path_mismatches_name_expected_and_received(fake, path, body, message):
    fake.default = (200, body)
    with pytest.raises(LLMRequestError) as caught:
        client_for(fake.url, response={"output": path}).generate_with_metadata("p")
    assert message in str(caught.value) and caught.value.generation.raw == json.dumps(body)


def test_a_streamed_reply_is_read_as_a_list_of_events(fake):
    events = [{"event": "thought", "tool": ""}, {"event": "message", "answer": "Home 300"}, {"event": "thought", "tool": "prices"},
              {"event": "message", "answer": " costs\u2028"}, {"event": "message", "answer": "7 900.\n"}, {"event": "end", "docs": [{"name": "plans.md"}]}]
    paths = {"output": "[*].answer", "contexts": "[*].docs[*]", "tool_calls": "[*].tool"}
    lines = [json.dumps(event, ensure_ascii=False) for event in events]
    for body in ("event: ping\n\n" + "".join(f"data: {line}\r\n\r\n" for line in lines) + "data: [DONE]\n\n", "\n".join(lines)):
        fake.default = (200, body)
        generation = client_for(fake.url, response=paths).generate_with_metadata("p")
        assert (generation.text, generation.contexts, generation.tool_calls) == ("Home 300 costs\u20287 900.", [{"name": "plans.md"}], ["prices"])
    with pytest.raises(LLMRequestError, match=r"received an array of 6 items; the reply is a stream of 6 events, so paths start with \[\*\]"):
        client_for(fake.url).generate_with_metadata("p")


def test_a_body_that_is_not_json_names_the_content_type(fake):
    fake.default = (200, "plain words")
    with pytest.raises(LLMRequestError, match="expected a JSON body, received Content-Type text/plain; body: plain words"):
        client_for(fake.url).generate_with_metadata("p")


def test_optional_paths_are_skipped_when_absent_and_a_non_array_is_a_mismatch(monkeypatch, tmp_path, fake):
    fake.default = (200, {"answer": "x"})
    generation = client_for(fake.url, response={"output": "answer", "contexts": "chunks", "tool_calls": "a.b"}).generate_with_metadata("p")
    assert (generation.contexts, generation.tool_calls) == (None, None)
    assert generation.metadata["missing"] == {
        "contexts": "response.contexts path 'chunks': expected an object with key 'chunks' at $, received an object with keys answer",
        "tool_calls": "response.tool_calls path 'a.b': expected an object with key 'a' at $, received an object with keys answer"}
    fake.default = (200, {"answer": "x", "chunks": None})
    generation = client_for(fake.url).generate_with_metadata("p")
    assert generation.contexts is None and "missing" not in generation.metadata
    empty = client_for(fake.url, response={"output": "answer", "contexts": "docs", "tool_calls": "used", "missing_is_empty": True}).generate_with_metadata("p")
    assert (empty.contexts, empty.tool_calls) == ([], []) and empty.metadata["missing"]["tool_calls"].endswith("(counted as none used)")
    fake.default = (200, {"answer": "x", "steps": [{"docs": ["a"]}, {}, {"docs": ["b"]}]})
    assert client_for(fake.url, response={"output": "answer", "contexts": "steps[*].docs[*]"}).generate_with_metadata("p").contexts == ["a", "b"]
    fake.default = (200, {"answer": "x", "chunks": "text"})
    with pytest.raises(LLMRequestError, match=r"response.contexts path 'chunks': expected an array at \$.chunks, received a string"):
        client_for(fake.url).generate_with_metadata("p")

    setup(monkeypatch, tmp_path, fake.url)
    fake.default = (200, {"answer": "4"})
    job = new_job(limit=1)
    run_job(job.job_id)
    for item in traces(job.job_id):
        assert (item["error_type"], item["is_correct"]) == (None, True)
        assert "contexts" not in item["target_result"] and item["target_result"]["raw"] == '{"answer": "4"}'


def test_an_old_database_gains_the_column_and_old_rows_read_null(tmp_path):
    db = tmp_path / "targets.duckdb"
    conn = duckdb.connect(str(db))
    conn.execute("""CREATE TABLE test_results (
        run_id TEXT NOT NULL, test_case_id TEXT NOT NULL, attempt_index INTEGER NOT NULL, dataset_version TEXT, category TEXT,
        test_source TEXT, prompt TEXT, expected_answer TEXT, oracle_type TEXT, raw_output TEXT, normalized_output TEXT,
        actual_answer TEXT, expected_answer_normalized TEXT, actual_answer_normalized TEXT, is_correct BOOLEAN NOT NULL,
        score DOUBLE NOT NULL, latency_ms DOUBLE NOT NULL, latency_source TEXT, error_type TEXT, explanation TEXT,
        oracle_details_json TEXT, error_taxonomy TEXT, critical_error_flag BOOLEAN, normalized_answer TEXT,
        PRIMARY KEY (run_id, test_case_id, attempt_index))""")
    conn.execute("INSERT INTO test_results VALUES ('r','old',1,'v1','c','s','p','4','exact_match','4','4','4','4','4',TRUE,1,5,"
                 "'measured',NULL,NULL,'{}','none',FALSE,'4')")
    conn.close()
    initialize_schema()
    new = domain.TestResult(run_id="r", test_case_id="new", is_correct=True, score=1.0, latency_ms=5.0, prompt="p", actual_answer="4",
                     target_result_json=json.dumps({"raw": "{}"}))
    insert_batch_results([new], finalize=False)
    _, items = fetch_traces_page(run_id="r", include_target_result=True)
    assert {item["test_case_id"]: item["target_result"] for item in items} == {"old": None, "new": {"raw": "{}"}}
    assert query(tmp_path, "SELECT test_case_id, target_result_json FROM test_results ORDER BY 1") == [("new", '{"raw": "{}"}'), ("old", None)]


def test_existing_providers_store_nothing_new_and_keep_their_explanation(tmp_path):
    job = create_job(EvaluationJobCreate(provider="mock", model_name="mock-failing", input_path="sample_test_cases.jsonl", limit=1))
    run_job(job.job_id)
    rows = query(tmp_path, "SELECT target_result_json, explanation, error_type FROM test_results")
    assert rows == [(None, "Model generation failed before oracle evaluation: RuntimeError", "RuntimeError")]
    assert "target_result" not in traces(job.job_id, target_result=False)[0]
    assert traces(job.job_id)[0]["target_result"] is None


def _run(provider: str, mode: str) -> dict:
    configuration = {"oracle_profile": "default", "timeout_seconds": 30, "seed": 42, "top_p": None}
    return {"status": "completed", "provider": provider, "mode": mode, "dataset_version": "v1", "evaluation_mode": "regression",
            "temperature": 0.0, "max_output_tokens": 128, "repeat_count": 1,
            "metadata": json.dumps({"dataset_sha256": "x", "configuration": configuration})}


def test_http_compares_with_other_real_runs_and_is_flagged_against_mock():
    def issues(first: tuple[str, str], second: tuple[str, str]) -> list[str]:
        return eligibility({"a": _run(*first), "b": _run(*second)}, {"a": [], "b": []})["issues"]

    for other in (("ollama", "real_local"), ("openai_compatible", "real_api"), ("http", "real_api")):
        assert not {"provider", "mode"} & set(issues(("http", "real_api"), other))
    assert {"provider", "mode"} <= set(issues(("http", "real_api"), ("mock", "mock")))


def test_there_is_no_fallback_without_the_configured_target(monkeypatch, tmp_path, fake):
    with pytest.raises(ValueError, match="provider http needs its configured target"):
        build_llm_client(provider="http", run_mode="real_api", model_name="m", target=None)
    setup(monkeypatch, tmp_path, fake.url)
    job = new_job()
    monkeypatch.delenv("LLM_RELIABILITY_CONFIG")
    with pytest.raises(ValueError, match="needs a config file"):
        run_job(job.job_id)
    assert "needs a config file" in get_job(job.job_id).failure_reason and fake.requests == []


def test_a_large_body_is_cut_for_storage_and_a_huge_one_is_an_error(monkeypatch, tmp_path, fake):
    setup(monkeypatch, tmp_path, fake.url)
    fake.default = (200, {"answer": "4", "pad": "y" * 200_000})
    job = new_job(limit=1)
    run_job(job.job_id)
    raw = traces(job.job_id)[0]["target_result"]["raw"]
    suffix = f"... [truncated, {len(json.dumps(fake.default[1]))} characters in total]"
    assert len(raw) == 65_536 + len(suffix) and raw.endswith(suffix)

    fake.default = (200, {"answer": "4", "pad": "y" * 1_100_000})
    with pytest.raises(LLMRequestError, match="expected a body of at most 1048576 bytes, received 11"):
        client_for(fake.url).generate_with_metadata("p")


def _openssl(*args: str, cwd: Path) -> None:
    subprocess.run(["openssl", *args], cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def pki(tmp_path):
    if shutil.which("openssl") is None:
        pytest.skip("the openssl CLI is not installed")
    pki_dir = tmp_path / "pki"
    pki_dir.mkdir()
    _openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", "ca.key", "-out", "ca.pem", "-subj", "/CN=test-ca",
             "-days", "2", "-addext", "basicConstraints=critical,CA:TRUE", "-addext", "keyUsage=critical,keyCertSign,cRLSign", cwd=pki_dir)
    (pki_dir / "san.ext").write_text("subjectAltName=IP:127.0.0.1\nauthorityKeyIdentifier=keyid\n")
    for name in ("server", "client"):
        _openssl("req", "-newkey", "rsa:2048", "-nodes", "-keyout", f"{name}.key", "-out", f"{name}.csr", "-subj", f"/CN={name}", cwd=pki_dir)
        _openssl("x509", "-req", "-in", f"{name}.csr", "-CA", "ca.pem", "-CAkey", "ca.key", "-CAcreateserial", "-out", f"{name}.pem",
                 "-days", "2", "-extfile", "san.ext", cwd=pki_dir)
    _openssl("rsa", "-in", "client.key", "-aes256", "-out", "client-enc.key", "-passout", "pass:pw", cwd=pki_dir)
    return pki_dir


def tls_server(pki: Path, *, require_client_cert: bool = False) -> FakeTarget:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(pki / "server.pem", pki / "server.key")
    if require_client_cert:
        context.verify_mode = ssl.CERT_REQUIRED
        context.load_verify_locations(pki / "ca.pem")
    return FakeTarget(tls=context)


def test_tls_needs_the_ca_bundle_and_supports_a_client_certificate(monkeypatch, tmp_path, pki, sleeps):
    server = tls_server(pki)
    try:
        setup(monkeypatch, tmp_path, server.url)
        job = new_job()
        with pytest.raises(LLMConnectionError, match=r"TLS certificate verification failed for .*targets\.rag\.http\.ca_bundle or SSL_CERT_FILE"):
            run_job(job.job_id)
        assert server.requests == []
        setup(monkeypatch, tmp_path, server.url, ca_bundle=str(pki / "ca.pem"))
        assert run_job(new_job().job_id).job.status == "completed" and len(server.requests) == 4
    finally:
        server.close()
    mutual = tls_server(pki, require_client_cert=True)
    try:
        generation = client_for(mutual.url, ca_bundle=str(pki / "ca.pem"), client_cert=str(pki / "client.pem"),
                                client_key=str(pki / "client.key")).generate_with_metadata("p")
        assert generation.text == "4" and len(mutual.requests) == 1
    finally:
        mutual.close()


@pytest.mark.parametrize(("overrides", "key"), [
    ({"client_cert": "client.pem", "client_key": "client-enc.key"}, "client_cert"),
    ({"client_cert": "client.pem", "client_key": "missing.key"}, "client_key"),
    ({"client_cert": "missing.pem"}, "client_cert"),
    ({"ca_bundle": "missing-ca.pem"}, "ca_bundle"),
])
def test_unusable_tls_files_fail_job_creation_naming_the_key(monkeypatch, tmp_path, pki, overrides, key):
    setup(monkeypatch, tmp_path, "https://127.0.0.1:9", **{name: str(pki / value) for name, value in overrides.items()})
    with pytest.raises(ValueError, match=rf"targets\.rag\.http\.{key}: cannot load ") as caught:
        new_job()
    assert "pw" not in str(caught.value).replace(str(pki), "")
