"""`POST /targets/{id}/check`: one prompt through a configured target, nothing stored, no secret returned."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from llm_reliability_analytics.main import app
from llm_reliability_analytics.runner.test_runner import RAW_LIMIT
from llm_reliability_analytics.storage.db import initialize_schema
from support import RAW, everything_stored, isolated, use_config  # noqa: F401 - isolated is an autouse fixture

KEY = "sk-check-secret-77"
ANSWER = {"answer": "OK", "chunks": ["alpha"], "tools": [{"name": "search"}]}
CHAT = {"model": "served-m", "choices": [{"message": {"content": "OK"}, "finish_reason": "stop"}]}


class FakeServer:
    """Every POST gets `reply`, or with `echo` the request's Authorization inside the answer."""

    def __init__(self) -> None:
        self.requests: list[dict] = []
        self.status, self.reply, self.echo = 200, ANSWER, False
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def send(self, status, body):
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):  # noqa: N802
                self.send(404, {})

            def do_POST(self):  # noqa: N802
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                auth = self.headers.get("Authorization")
                outer.requests.append({"path": self.path, "auth": auth, "body": body})
                reply = outer.reply
                if outer.echo:
                    reply = {"answer": auth, "choices": [{"message": {"content": f"got {auth}"}, "finish_reason": auth}]}
                self.send(outer.status, reply)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.root = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()


@pytest.fixture
def fake():
    server = FakeServer()
    yield server
    server.server.shutdown()
    server.server.server_close()


@pytest.fixture
def configured(monkeypatch, tmp_path, fake):
    config = tmp_path / "llmrel.yaml"
    config.write_text(json.dumps({
        "version": 1,
        "targets": [
            {"id": "rag", "provider": "http", "model": "r", "http": {
                "url": f"{fake.root}/ask", "body": {"q": "{{prompt}}", "seed": "{{seed}}"},
                "response": {"output": "answer", "contexts": "chunks", "tool_calls": "tools"},
                "auth": {"type": "bearer", "token_env": "CHECK_KEY"}}},
            {"id": "vllm", "provider": "openai_compatible", "model": "m", "base_url": f"{fake.root}/v1", "api_key_env": "CHECK_KEY"},
        ],
        "defaults": {"seed": 7, "max_tokens": 16},
        "datasets": [{"id": "sample", "path": str(RAW / "sample_test_cases.jsonl")}]}))
    use_config(monkeypatch, config)
    monkeypatch.setenv("CHECK_KEY", KEY)


def check(target: str, body: dict | None = None):
    return TestClient(app).post(f"/targets/{target}/check", json=body)


def test_http_target_shows_the_raw_body_beside_the_extracted_fields_and_stores_nothing(configured, fake, tmp_path):
    db = tmp_path / "targets.duckdb"
    initialize_schema()
    before = everything_stored(db)
    result = check("rag").json()
    assert (result["ok"], result["error"], result["output"]) == (True, None, "OK")
    assert (result["contexts"], result["tool_calls"]) == (ANSWER["chunks"], ANSWER["tools"])
    assert result["raw"] == json.dumps(ANSWER) and result["latency_ms"] > 0
    assert result["metadata"] == {"status_code": 200, "tries": 1} and result["fingerprint"]["server_kind"] == "http"
    assert fake.requests[0]["body"] == {"q": "Reply with the single word OK.", "seed": 7}
    assert everything_stored(db) == before


def test_openai_target_success_uses_the_config_defaults(configured, fake):
    fake.reply = CHAT
    result = check("vllm", {"prompt": "hi"}).json()
    assert (result["ok"], result["output"], result["raw"]) == (True, "OK", json.dumps(CHAT))
    assert result["fingerprint"]["response_model"] == "served-m"
    body = fake.requests[0]["body"]
    assert (body["messages"][0]["content"], body["seed"], body["max_tokens"]) == ("hi", 7, 16)


@pytest.mark.parametrize("target", ["rag", "vllm"])
def test_provider_failure_returns_the_error_and_the_raw_body(configured, fake, target):
    fake.status, fake.reply = 500, {"detail": "boom"}
    response = check(target)
    result = response.json()
    assert response.status_code == 200 and result["ok"] is False and result["output"] is None
    assert result["error_type"] == "LLMRequestError" and "500" in result["error"]
    assert result["raw"] == json.dumps({"detail": "boom"})


def test_shape_mismatch_and_a_long_body_is_cut(configured, fake):
    fake.reply = {"unexpected": "x" * RAW_LIMIT}
    result = check("rag").json()
    assert result["ok"] is False and "expected an object with key 'answer'" in result["error"]
    assert result["raw"].endswith(" characters in total]") and len(result["raw"]) < RAW_LIMIT + 100


@pytest.mark.parametrize("target", ["rag", "vllm"])
@pytest.mark.parametrize("status", [200, 500])
def test_an_echoed_key_never_comes_back(configured, fake, target, status):
    fake.echo, fake.status = True, status
    response = check(target)
    assert response.status_code == 200 and KEY not in response.text and "[redacted]" in response.text


def test_the_payload_cannot_set_url_headers_key_or_model(configured, fake):
    fake.reply = CHAT
    check("vllm", {"url": "http://127.0.0.1:1/", "base_url": "http://127.0.0.1:1/v1", "headers": {"X": "y"},
                   "api_key": "attacker", "model": "other"})
    assert [(r["path"], r["auth"], r["body"]["model"]) for r in fake.requests] == [("/v1/chat/completions", f"Bearer {KEY}", "m")]


def test_configuration_errors_are_400_with_the_reason(configured, monkeypatch):
    unknown = check("nope")
    assert unknown.status_code == 400 and "Unknown target 'nope'" in unknown.json()["detail"]
    for prompt in ("", "x" * 4001):
        assert check("vllm", {"prompt": prompt}).status_code == 422
    monkeypatch.delenv("CHECK_KEY")
    for target in ("rag", "vllm"):
        missing = check(target)
        assert missing.status_code == 400 and "CHECK_KEY is not set" in missing.json()["detail"]
    monkeypatch.delenv("LLM_RELIABILITY_CONFIG")
    built_in = check("vllm")
    assert built_in.status_code == 400 and "needs a config file" in built_in.json()["detail"]
