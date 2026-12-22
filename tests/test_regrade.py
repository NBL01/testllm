import json

import pytest
from fastapi.testclient import TestClient

from llm_reliability_analytics.main import app
from llm_reliability_analytics.runner.mock_client import MockLLMClient
from llm_reliability_analytics.storage.db import get_connection

CURATED = "data/raw/curated_realistic_v2.jsonl"
WRONG_YEAR = {"test_case_id": "cr-005", "oracle_type": "exact_match", "expected_answer": "1999", "metadata": {}}


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(tmp_path / "regrade.duckdb"))
    with TestClient(app) as test_client:
        yield test_client


def finished_job(client, **fields) -> dict:
    job = client.post("/evaluation-jobs", json={"input_path": CURATED, "limit": 8, "repeat_count": 2, **fields}).json()
    assert client.post(f"/evaluation-jobs/{job['job_id']}/run?wait=true").status_code == 200
    return client.get(f"/evaluation-jobs/{job['job_id']}").json()


def regrade(client, job, **body):
    return client.post(f"/evaluation-jobs/{job['job_id']}/regrade", json=body)


def comparison(client, first, second):
    return client.post("/internal/metrics/compare", json={"run_ids": [first["linked_run_id"], second["linked_run_id"]]})


def test_preview_stores_nothing_and_save_makes_a_new_job_without_calling_the_model(client, monkeypatch):
    source = finished_job(client)
    monkeypatch.setattr(MockLLMClient, "generate", lambda *_: pytest.fail("the model was called"))
    preview = regrade(client, source, edits=[WRONG_YEAR]).json()
    assert (preview["attempts"], preview["passed_after"] - preview["passed_before"], preview["job"]) == (16, 2, None)
    assert [(item["was_correct"], item["is_correct"]) for item in preview["items"]] == [(False, True)] * 2
    assert client.get("/evaluation-jobs").json()["total"] == 1

    saved = regrade(client, source, edits=[WRONG_YEAR], save=True).json()["job"]
    view = client.get(f"/evaluation-jobs/{saved['job_id']}").json()
    assert (view["status"], view["regraded_from"], view["passed_attempts"]) == ("completed", source["job_id"], preview["passed_after"])
    assert view["dataset_sha256"] != source["dataset_sha256"]
    after = client.get(f"/evaluation-jobs/{source['job_id']}").json()
    assert (after["passed_attempts"], after["dataset_snapshot"]) == (source["passed_attempts"], source["dataset_snapshot"])


def test_the_other_run_becomes_comparable_after_grading_it_with_the_same_rules(client):
    first, second = finished_job(client), finished_job(client, model_name="mock-noisy")
    fixed = regrade(client, first, edits=[WRONG_YEAR], save=True).json()["job"]
    assert comparison(client, second, fixed).status_code == 409
    matched = regrade(client, second, rules_from_job_id=fixed["job_id"], save=True).json()["job"]
    assert matched["dataset_sha256"] == fixed["dataset_sha256"]
    assert comparison(client, matched, fixed).status_code == 200


def test_generation_errors_and_raw_responses_survive(client, monkeypatch):
    monkeypatch.setattr(MockLLMClient, "generate", lambda *_: (_ for _ in ()).throw(TimeoutError("slow")))
    source = finished_job(client, limit=1)
    conn = get_connection()
    conn.execute("UPDATE test_results SET target_result_json = '{\"raw\": \"x\"}' WHERE run_id = ?", [source["linked_run_id"]])
    conn.close()
    saved = regrade(client, source, save=True).json()["job"]
    conn = get_connection()
    rows = conn.execute("SELECT run_id, error_type, explanation, is_correct, target_result_json FROM test_results").fetchall()
    conn.close()
    old, new = ({row[1:] for row in rows if row[0] == job["linked_run_id"]} for job in (source, saved))
    assert old == new and {row[0] for row in new} == {"TimeoutError"}


@pytest.mark.parametrize(("body", "status", "reason"), [
    ({"edits": [{**WRONG_YEAR, "test_case_id": "nope"}]}, 400, "Unknown test case"),
    ({"edits": [{**WRONG_YEAR, "oracle_type": "regex_match", "expected_answer": "("}], "save": True}, 400, "cr-005 cannot be used"),
    ({"edits": [{**WRONG_YEAR, "oracle_type": "invented"}]}, 422, ""),
    ({"rules_from_job_id": "other"}, 400, "different questions"),
    ({"rules_from_job_id": "missing"}, 404, "not found"),
])
def test_a_rule_that_cannot_be_applied_is_refused(client, body, status, reason):
    source = finished_job(client)
    if body.get("rules_from_job_id") == "other":
        body = {"rules_from_job_id": finished_job(client, limit=3)["job_id"]}
    response = regrade(client, source, **body)
    assert response.status_code == status and reason in json.dumps(response.json())


def test_a_job_without_a_dataset_snapshot_is_refused(client):
    old, new = finished_job(client, limit=1), finished_job(client, limit=1)
    conn = get_connection()
    conn.execute("UPDATE evaluation_jobs SET dataset_snapshot = NULL WHERE job_id = ?", [old["job_id"]])
    conn.close()
    assert regrade(client, old).status_code == 400
    assert regrade(client, old, rules_from_job_id=new["job_id"]).status_code == 400
    assert regrade(client, new, rules_from_job_id=old["job_id"]).status_code == 400


def test_an_unfinished_job_is_refused(client):
    draft = client.post("/evaluation-jobs", json={"input_path": CURATED, "limit": 1}).json()
    assert regrade(client, draft).status_code == 409
