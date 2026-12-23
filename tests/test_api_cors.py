"""Who may talk to the API: its own pages, the development client and the systems under test."""

import os

from fastapi.testclient import TestClient

from llm_reliability_analytics.api.local_only import ALLOWED_HOSTS_ENV
from llm_reliability_analytics.cli import llmrel
from llm_reliability_analytics.main import app


def test_preflight_options_for_evaluation_jobs_is_allowed() -> None:
    client = TestClient(app)
    response = client.options(
        "/evaluation-jobs",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "POST",
        },
    )

    assert response.status_code == 200
    assert response.headers.get("access-control-allow-origin") == "http://localhost:3000"


def test_only_the_testers_own_host_names_are_answered() -> None:
    client = TestClient(app)
    for host in ("127.0.0.1:8000", "localhost:8000", "[::1]:8000", "LOCALHOST"):
        assert client.get("/health", headers={"Host": host}).status_code == 200
    for host in ("evil.example", "evil.example:8000", "127.0.0.1.evil.example", "[::1", ""):
        assert client.get("/health", headers={"Host": host}).status_code == 403
    refused = client.post("/telemetry/agent/v1/traces", headers={"Host": "host.docker.internal:8000"})
    assert refused.status_code == 403 and "LLM_RELIABILITY_ALLOWED_HOSTS" in refused.json()["detail"]
    assert client.get("/recorder/agent/api/tags", headers={"Host": "evil.example"}).status_code == 403


def test_another_website_cannot_change_anything(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(tmp_path / "origin.duckdb"))
    client = TestClient(app)

    def start(origin: str) -> int:
        return client.post("/evaluation-jobs/process-queue", headers={"Origin": origin, "Host": "127.0.0.1:8000"}).status_code

    assert [start(origin) for origin in ("https://evil.example", "null", "http://127.0.0.1:9999")] == [403, 403, 403]
    assert [start(origin) for origin in ("http://127.0.0.1:8000", "http://localhost:3000")] == [202, 202]
    read = client.get("/health", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in read.headers  # so the browser keeps the answer from that site


def test_the_api_reference_needs_no_internet() -> None:
    client = TestClient(app)
    assert [client.get(path).status_code for path in ("/docs", "/redoc", "/openapi.json")] == [404, 404, 200]


def test_serving_on_another_address_allows_it_and_warns(monkeypatch, capsys) -> None:
    monkeypatch.setenv(ALLOWED_HOSTS_ENV, "tester.internal")
    monkeypatch.setattr("uvicorn.run", lambda *_, **__: None)
    assert llmrel.main(["serve", "--host", "192.0.2.7"]) == 0
    assert os.environ[ALLOWED_HOSTS_ENV] == "tester.internal,192.0.2.7" and "no login" in capsys.readouterr().err
    assert llmrel.main(["serve"]) == 0
    assert os.environ[ALLOWED_HOSTS_ENV] == "tester.internal,192.0.2.7" and capsys.readouterr().err == ""
