"""Recommendation verdicts, and studies end to end on the mock models."""

import json
import time

import pytest
from fastapi.testclient import TestClient

from llm_reliability_analytics.analytics.recommendation import holm_adjust, recommend
from llm_reliability_analytics.main import app
from llm_reliability_analytics.models.domain import TestResult as Result
from llm_reliability_analytics.storage.evaluation_job_repository import update_evaluation_job
from llm_reliability_analytics.workflow.evaluation_jobs import retry_job
from support import isolated, use_config  # noqa: F401 - isolated is an autouse fixture

CURATED = "data/raw/curated_realistic_v2.jsonl"


def rows(passed: list[int], k: int = 3, latency: float = 10.0) -> list[Result]:
    return [Result(run_id="r", test_case_id=f"c{case}", attempt_index=attempt + 1, category="json", oracle_type="exact_match",
                   is_correct=attempt < count, score=float(attempt < count), latency_ms=latency,
                   error_type=None if attempt < count else "json_parse_error")
            for case, count in enumerate(passed) for attempt in range(k)]


def standings(result: dict) -> dict[str, str]:
    return {row["id"]: row["standing"] for row in result["ranking"]}


def test_a_clear_winner_beats_every_other_candidate_and_names_the_weakness():
    result = recommend({"a": rows([3] * 40), "b": rows([3] * 20 + [0] * 20), "c": rows([0] * 40)})
    assert result["verdict"] == "clear_winner" and result["top_tier"] == ["a"]
    assert standings(result) == {"a": "leader", "b": "worse", "c": "worse"}
    assert result["ranking"][1]["weakest"] == {"category": "json", "failed_cases": 20, "cases": 40, "error_type": "json_parse_error"}


def test_a_tie_is_top_tier_and_the_faster_candidate_leads():
    result = recommend({"slow": rows([3] * 40, latency=90.0), "fast": rows([3] * 40)})
    assert result["verdict"] == "top_tier" and result["top_tier"] == ["fast", "slow"]


def test_too_few_differing_cases_is_insufficient_evidence():
    result = recommend({"a": rows([3] * 40), "b": rows([3] * 36 + [0] * 4)})
    assert result["verdict"] == "insufficient_evidence" and standings(result)["b"] == "unresolved"


def test_a_preview_dataset_never_has_a_clear_winner():
    result = recommend({"a": rows([3] * 12), "b": rows([0] * 12)})
    assert result["preview"] and result["verdict"] == "top_tier" and result["top_tier"] == ["a"]


def test_two_equal_candidates_on_a_tiny_dataset_are_not_called_similar():
    result = recommend({"a": rows([3] * 10), "b": rows([3] * 10)})
    assert result["verdict"] == "insufficient_evidence" and standings(result)["b"] == "unresolved"


def test_holm_changes_the_verdict_with_three_candidates():
    six_worse = rows([3] * 34 + [0] * 6)  # sign test p = 0.03125
    assert recommend({"a": rows([3] * 40), "b": six_worse})["verdict"] == "clear_winner"
    assert recommend({"a": rows([3] * 40), "b": six_worse, "c": six_worse})["verdict"] != "clear_winner"
    assert holm_adjust([0.04, 0.01, 0.03]) == pytest.approx([0.06, 0.03, 0.06])


def study(client: TestClient, *models: str, **extra) -> dict:
    created = client.post("/studies", json={"input_path": CURATED, "candidates": [
        {"provider": "mock", "model_name": model} for model in models], **extra})
    assert created.status_code == 201, created.text
    return created.json()


def finish(client: TestClient, study_id: str) -> dict:
    assert client.post(f"/studies/{study_id}/start").status_code == 202
    deadline = time.monotonic() + 60
    while not (current := client.get(f"/studies/{study_id}").json())["finished"]:
        assert time.monotonic() < deadline
        time.sleep(0.05)
    return current


def test_a_study_runs_only_after_start_and_ranks_the_failing_model_last():
    with TestClient(app) as client:
        created = study(client, "mock-failing", "mock-baseline", "mock-noisy")
        assert (created["total_calls"], created["started"], created["recommendation"]) == (270, False, None)
        done = finish(client, created["study_id"])
        labels = {job["job_id"]: job["label"] for job in done["jobs"]}
        ranking = done["recommendation"]["ranking"]
        assert labels[ranking[-1]["id"]] == "mock-failing" and (ranking[-1]["standing"], ranking[-1]["failed_calls"]) == ("failed_calls", 90)
        assert done["recommendation"]["verdict"] == "insufficient_evidence"
        assert [item["study_id"] for item in client.get("/studies").json()] == [created["study_id"]]
        guide = client.get("/guide").json()
        assert guide["steps"] == {"demo_run": True, "configure_target": False, "real_run": False, "ask_advisor": True}


def test_a_failed_candidate_is_left_out_and_its_retry_rejoins():
    with TestClient(app) as client:
        created = study(client, "mock-baseline", "mock-noisy")
        noisy = created["jobs"][1]["job_id"]
        update_evaluation_job(noisy, status="failed", failure_reason="boom")
        done = finish(client, created["study_id"])
        assert done["recommendation"]["verdict"] == "insufficient_evidence" and len(done["recommendation"]["ranking"]) == 1
        retried = retry_job(noisy)
        assert [job["job_id"] for job in client.get(f"/studies/{created['study_id']}").json()["jobs"]] == [done["jobs"][0]["job_id"], retried.job_id]
        assert retry_job(done["jobs"][0]["job_id"]).study_id is None


@pytest.mark.parametrize(("body", "reason"), [
    ({"candidates": [{"provider": "mock", "model_name": "mock-baseline"}] * 2}, "must differ"),
    ({"candidates": [{"provider": "mock", "model_name": "mock-baseline"}, {"provider": "ollama", "model_name": "x"}]}, "Mock and real"),
    ({"candidates": [{"provider": "mock", "model_name": "mock-baseline"}, {"provider": "mock", "model_name": "nope"}]}, "Unsupported mock"),
    ({"repeat_count": 1, "candidates": [{"provider": "mock", "model_name": "mock-baseline"}, {"provider": "mock", "model_name": "mock-noisy"}]}, "2 or more"),
])
def test_a_bad_study_is_refused_before_any_job_is_stored(body, reason):
    with TestClient(app) as client:
        response = client.post("/studies", json={"input_path": CURATED, **body})
        assert response.status_code == 400 and reason in response.json()["detail"]
        assert client.get("/evaluation-jobs").json()["total"] == 0


def test_version_labels_stay_with_their_own_candidate():
    with TestClient(app) as client:
        created = client.post("/studies", json={"input_path": CURATED, "candidates": [
            {"provider": "mock", "model_name": "mock-baseline", "model_version": "0.02"},
            {"provider": "mock", "model_name": "mock-noisy"}]}).json()
        assert [job["model_version"] for job in created["jobs"]] == ["0.02", "n/a"]


def test_with_a_config_candidates_are_targets_and_the_config_dataset_is_offered(monkeypatch, tmp_path):
    path = tmp_path / "llmrel.yaml"
    path.write_text(json.dumps({"version": 1, "defaults": {"repeat_count": 1, "temperature": 0.5},
                                "targets": [{"id": "a", "provider": "mock", "model": "mock-baseline", "model_version": "0.03"},
                                            {"id": "b", "provider": "mock", "model": "mock-noisy"}],
                                "datasets": [{"id": "mine", "path": "cases.jsonl"}]}))
    use_config(monkeypatch, path)
    with TestClient(app) as client:
        created = client.post("/studies", json={"input_path": CURATED, "candidates": [{"target_id": "a"}, {"target_id": "b"}]}).json()
        assert (created["repeat_count"], created["temperature"]) == (3, 0.5)
        assert [job["label"] for job in created["jobs"]] == ["a \u00b7 0.03", "b"]
        assert client.get("/evaluation-jobs/options").json()["datasets"][-1]["id"] == "config:mine"
        assert client.get("/guide").json()["demo_job"]["target_id"] == "a"
