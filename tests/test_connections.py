import json

import pytest
from fastapi.testclient import TestClient

from llm_reliability_analytics.main import app
from llm_reliability_analytics.storage.db import get_connection
from tests.test_http_target import fake  # noqa: F401 - fixture

SAMPLE = {"input_path": "sample_test_cases.jsonl", "limit": 1}


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(tmp_path / "connections.duckdb"))
    monkeypatch.delenv("LLM_RELIABILITY_CONFIG", raising=False)
    return TestClient(app)


def definition(url: str, name: str = "bot", auth: bool = True) -> str:
    return (f"version: 1\ntargets:\n  - id: {name}\n    provider: http\n    model: {name}\n    settings: {{top_k: 5}}\n    http:\n      url: {url}\n"
            "      body: {q: '{{prompt}}', k: '{{top_k}}'}\n      response: {output: answer}\n"
            + ("      auth: {type: bearer, token_env: BOT_KEY}\n" if auth else ""))


def save(client, text: str, key: str = "") -> dict:
    response = client.post("/connections", json={"config": text, "key": key})
    return response.json() | {"status": response.status_code}


def test_a_saved_connection_runs_a_job_and_its_key_is_sent_but_never_shown(client, fake):  # noqa: F811
    fake.default = (200, {"answer": "4 for sk-SECRET"})
    saved = save(client, definition(fake.url), " sk-SECRET ")
    assert (saved["status"], saved["has_key"], saved["definition"]["http"]["url"]) == (201, True, fake.url)
    options = client.get("/evaluation-jobs/options").json()
    assert ([target["id"] for target in options["targets"]], options["target_required"], options["defaults"]) == (["bot"], False, None)
    assert client.post("/targets/bot/check").json()["output"] == "4 for [redacted]"
    job = client.post("/evaluation-jobs", json={**SAMPLE, "target_id": "bot", "settings": {"top_k": 9}}).json()
    client.post(f"/evaluation-jobs/{job['job_id']}/run?wait=true")
    assert fake.requests[-1]["headers"]["authorization"] == "Bearer sk-SECRET" and fake.requests[-1]["body"]["k"] == 9
    shown = [client.get(path).text for path in ("/connections", "/evaluation-jobs/options", f"/evaluation-jobs/{job['job_id']}",
                                                f"/evaluation-jobs/{job['job_id']}/traces?only_failed=false&include_target_result=true")]
    assert "sk-SECRET" not in "".join(shown) and "[redacted]" in shown[-1]
    conn = get_connection()
    try:
        assert conn.execute("SELECT definition LIKE '%SECRET%', key FROM connections").fetchall() == [(False, "sk-SECRET")]
    finally:
        conn.close()


def test_built_in_models_stay_beside_saved_connections(client):
    save(client, definition("http://127.0.0.1:1/ask", auth=False))
    assert client.post("/evaluation-jobs", json=SAMPLE).status_code == 201
    assert client.get("/guide").json()["demo_job"]["model_name"] == "mock-baseline"
    assert "Unknown target" in client.post("/evaluation-jobs", json={**SAMPLE, "target_id": "other"}).json()["detail"]


def test_the_key_stays_with_its_server(client):
    save(client, definition("http://a.internal:9000/ask"), "one")
    assert save(client, definition("http://a.internal:9000/v2/ask"))["has_key"]
    refused = save(client, definition("http://b.internal:9000/ask"))
    assert (refused["status"], "enter the key again" in refused["detail"]) == (400, True)
    assert "a.internal" in json.dumps(client.get("/connections").json())
    assert save(client, definition("http://b.internal:9000/ask"), "two")["has_key"]
    assert not save(client, definition("http://b.internal:9000/ask", auth=False))["has_key"]


def test_a_connection_that_cannot_be_used_is_refused_with_its_reason(client):
    assert "connection:8: targets.0.http.url: " in save(client, definition("ftp://x"))["detail"]
    assert "one line" in save(client, definition("http://127.0.0.1:1/ask"), "two\nlines")["detail"]
    assert "one connection" in save(client, definition("http://127.0.0.1:1/a") + "  - {id: m, provider: mock, model: mock-baseline}\n")["detail"]
    assert client.get("/connections").json() == []


def test_the_file_wins_and_its_entries_cannot_be_saved_over(client, monkeypatch, tmp_path):
    save(client, definition("http://127.0.0.1:1/saved"))
    save(client, definition("http://127.0.0.1:1/other", "other"))
    (tmp_path / "llmrel.yaml").write_text("version: 1\ntargets: [{id: bot, provider: mock, model: mock-baseline}]\n")
    monkeypatch.setenv("LLM_RELIABILITY_CONFIG", str(tmp_path / "llmrel.yaml"))
    options = client.get("/evaluation-jobs/options").json()
    assert ([(target["id"], target["provider"]) for target in options["targets"]], options["target_required"]) == ([("bot", "mock"), ("other", "http")], True)
    assert "llmrel.yaml" in save(client, definition("http://127.0.0.1:1/new"))["detail"]
    assert client.post("/evaluation-jobs", json=SAMPLE).status_code == 400


def test_a_connection_can_be_deleted(client):
    save(client, definition("http://127.0.0.1:1/ask"), "k")
    assert [client.delete("/connections/bot").status_code for _ in range(2)] == [204, 404]
    assert client.get("/evaluation-jobs/options").json()["targets"] == []


def test_a_model_server_gets_the_saved_key(client, fake):  # noqa: F811
    fake.default = (200, {"choices": [{"message": {"content": "hi"}}]})
    save(client, f"version: 1\ntargets:\n  - {{id: llm, provider: openai_compatible, model: m, base_url: '{fake.url}', api_key_env: LLM_KEY}}\n", "sk-LLM")
    assert client.post("/targets/llm/check").json()["output"] == "hi"
    assert fake.requests[-1]["headers"]["authorization"] == "Bearer sk-LLM"
