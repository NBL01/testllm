import os
import time
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient

from llm_reliability_analytics.ingestion.loader import RAW_DATA_DIR
from llm_reliability_analytics.main import app
from llm_reliability_analytics.storage.db import get_connection
from llm_reliability_analytics.storage.evaluation_job_repository import list_evaluation_jobs


def test_evaluation_job_create_list_and_get(monkeypatch, tmp_path) -> None:
    db_path = tmp_path / "api_eval_jobs.duckdb"
    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(db_path))
    client = TestClient(app)

    create_response = client.post(
        "/evaluation-jobs",
        json={
            "input_path": "sample_test_cases.jsonl",
            "provider": "mock",
            "model_name": "mock-baseline",
            "evaluation_mode": "regression",
            "oracle_profile": "default",
            "notes": "mvp-jobs",
            "repeat_count": 1,
        },
    )
    assert create_response.status_code == 201
    created_payload = create_response.json()
    assert created_payload["status"] == "draft"
    assert created_payload["notes"] == "mvp-jobs"
    assert created_payload["linked_run_id"] is None
    job_id = created_payload["job_id"]

    list_response = client.get("/evaluation-jobs")
    assert list_response.status_code == 200
    list_payload = list_response.json()
    assert list_payload["total"] == 1
    assert list_payload["offset"] == 0
    assert list_payload["items"][0]["job_id"] == job_id

    get_response = client.get(f"/evaluation-jobs/{job_id}")
    assert get_response.status_code == 200
    get_payload = get_response.json()
    assert get_payload["job_id"] == job_id
    assert get_payload["status"] == "draft"


def test_evaluation_job_run_links_test_run(monkeypatch, tmp_path) -> None:
    db_path = tmp_path / "api_eval_jobs_run.duckdb"
    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(db_path))
    client = TestClient(app)

    create_response = client.post(
        "/evaluation-jobs",
        json={
            "input_path": "sample_test_cases.jsonl",
            "provider": "mock",
            "model_name": "mock-baseline",
            "evaluation_mode": "regression",
            "oracle_profile": "default",
            "repeat_count": 1,
            "limit": 3,
        },
    )
    assert create_response.status_code == 201
    job_id = create_response.json()["job_id"]

    run_response = client.post(f"/evaluation-jobs/{job_id}/run?wait=true")
    assert run_response.status_code == 200
    run_payload = run_response.json()
    assert run_payload["job"]["job_id"] == job_id
    assert run_payload["job"]["status"] == "completed"
    assert run_payload["job"]["linked_run_id"] is not None
    assert run_payload["job"]["started_at"] is not None
    assert run_payload["job"]["completed_at"] is not None
    assert run_payload["result"]["loaded_test_cases"] == 3
    assert run_payload["result"]["executed_test_cases"] == 3

    get_response = client.get(f"/evaluation-jobs/{job_id}")
    assert get_response.status_code == 200
    get_payload = get_response.json()
    assert get_payload["status"] == "completed"
    assert get_payload["linked_run_id"] == run_payload["job"]["linked_run_id"]
    assert get_payload["started_at"] is not None
    assert get_payload["completed_at"] is not None

    rerun_response = client.post(f"/evaluation-jobs/{job_id}/run?wait=true")
    assert rerun_response.status_code == 409
    assert "cannot run from status=completed" in rerun_response.json()["detail"]

    summary_response = client.get(f"/evaluation-jobs/{job_id}/summary")
    assert summary_response.status_code == 200
    summary_payload = summary_response.json()
    assert summary_payload["job"]["job_id"] == job_id
    assert summary_payload["report"]["total_test_cases"] == 3
    assert set(summary_payload) == {"job", "report"}

    failed_cases_response = client.get(f"/evaluation-jobs/{job_id}/failed-cases")
    assert failed_cases_response.status_code == 200
    failed_cases_payload = failed_cases_response.json()
    assert failed_cases_payload["total"] >= 0
    assert failed_cases_payload["offset"] == 0
    for item in failed_cases_payload["items"]:
        assert item["is_correct"] is False

    traces_response = client.get(f"/evaluation-jobs/{job_id}/traces")
    assert traces_response.status_code == 200
    traces_payload = traces_response.json()
    assert traces_payload["total"] >= 0
    assert traces_payload["offset"] == 0
    for item in traces_payload["items"]:
        assert item["run_id"] == run_payload["job"]["linked_run_id"]
        assert item["is_correct"] is False

    report_response = client.get(f"/evaluation-jobs/{job_id}/report")
    assert report_response.status_code == 200
    report_payload = report_response.json()
    assert report_payload["run_id"] == run_payload["job"]["linked_run_id"]
    assert "LLM Reliability Report" in report_payload["markdown_report"]

    client_report_response = client.get(f"/evaluation-jobs/{job_id}/client-report?failed_case_limit=5")
    assert client_report_response.status_code == 200
    client_report_payload = client_report_response.json()
    assert client_report_payload["run_id"] == run_payload["job"]["linked_run_id"]
    assert "generated_at" in client_report_payload
    assert client_report_payload["failed_case_total"] >= 0
    assert len(client_report_payload["failed_cases_sample"]) <= 5
    assert "LLM Reliability Report" in client_report_payload["markdown_report"]


def test_evaluation_job_queue_and_process(monkeypatch, tmp_path) -> None:
    db_path = tmp_path / "api_eval_jobs_queue.duckdb"
    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(db_path))
    client = TestClient(app)

    create_response = client.post(
        "/evaluation-jobs",
        json={
            "input_path": "sample_test_cases.jsonl",
            "provider": "mock",
            "model_name": "mock-baseline",
            "evaluation_mode": "regression",
            "oracle_profile": "default",
            "repeat_count": 1,
            "limit": 2,
        },
    )
    assert create_response.status_code == 201
    job_id = create_response.json()["job_id"]

    queue_response = client.post(f"/evaluation-jobs/{job_id}/queue")
    assert queue_response.status_code == 200
    queue_payload = queue_response.json()
    assert queue_payload["status"] == "queued"

    process_response = client.post("/evaluation-jobs/process-queue?wait=true&max_jobs=5")
    assert process_response.status_code == 200
    process_payload = process_response.json()
    assert process_payload["processed_count"] == 1
    assert process_payload["requested_max_jobs"] == 5
    assert process_payload["results"][0]["job"]["job_id"] == job_id
    assert process_payload["results"][0]["job"]["status"] == "completed"
    assert process_payload["results"][0]["job"]["linked_run_id"] is not None

    get_response = client.get(f"/evaluation-jobs/{job_id}")
    assert get_response.status_code == 200
    get_payload = get_response.json()
    assert get_payload["status"] == "completed"

    requeue_response = client.post(f"/evaluation-jobs/{job_id}/queue")
    assert requeue_response.status_code == 409
    assert "cannot be queued" in requeue_response.json()["detail"]


def test_evaluation_job_queue_processing_is_fifo(monkeypatch, tmp_path) -> None:
    db_path = tmp_path / "api_eval_jobs_queue_fifo.duckdb"
    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(db_path))
    client = TestClient(app)

    created_job_ids: list[str] = []
    for note in ["fifo-first", "fifo-second", "fifo-third"]:
        create_response = client.post(
            "/evaluation-jobs",
            json={
                "input_path": "sample_test_cases.jsonl",
                "provider": "mock",
                "model_name": "mock-baseline",
                "evaluation_mode": "regression",
                "oracle_profile": "default",
                "repeat_count": 1,
                "limit": 1,
                "notes": note,
            },
        )
        assert create_response.status_code == 201
        job_id = create_response.json()["job_id"]
        created_job_ids.append(job_id)
        queue_response = client.post(f"/evaluation-jobs/{job_id}/queue")
        assert queue_response.status_code == 200
        time.sleep(0.01)

    process_response = client.post("/evaluation-jobs/process-queue?wait=true&max_jobs=2")
    assert process_response.status_code == 200
    payload = process_response.json()
    assert payload["processed_count"] == 2
    processed_ids = [item["job"]["job_id"] for item in payload["results"]]
    assert processed_ids == created_job_ids[:2]

    remaining_response = client.get("/evaluation-jobs?status=queued&limit=10&offset=0")
    assert remaining_response.status_code == 200
    remaining_payload = remaining_response.json()
    assert remaining_payload["total"] == 1
    assert remaining_payload["items"][0]["job_id"] == created_job_ids[2]


def test_evaluation_job_queue_stats_and_empty_processor(monkeypatch, tmp_path) -> None:
    db_path = tmp_path / "api_eval_jobs_stats.duckdb"
    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(db_path))
    client = TestClient(app)

    empty_process_response = client.post("/evaluation-jobs/process-queue?wait=true&max_jobs=3")
    assert empty_process_response.status_code == 200
    empty_process_payload = empty_process_response.json()
    assert empty_process_payload["requested_max_jobs"] == 3
    assert empty_process_payload["processed_count"] == 0
    assert empty_process_payload["results"] == []

    create_response = client.post(
        "/evaluation-jobs",
        json={
            "input_path": "sample_test_cases.jsonl",
            "provider": "mock",
            "model_name": "mock-baseline",
            "evaluation_mode": "regression",
            "oracle_profile": "default",
            "repeat_count": 1,
            "limit": 1,
        },
    )
    assert create_response.status_code == 201
    job_id = create_response.json()["job_id"]

    stats_after_create = client.get("/evaluation-jobs/queue/stats")
    assert stats_after_create.status_code == 200
    create_stats_payload = stats_after_create.json()
    assert create_stats_payload["total"] == 1
    assert create_stats_payload["by_status"]["draft"] == 1
    assert create_stats_payload["by_status"]["queued"] == 0
    assert create_stats_payload["by_status"]["completed"] == 0

    queue_response = client.post(f"/evaluation-jobs/{job_id}/queue")
    assert queue_response.status_code == 200

    stats_after_queue = client.get("/evaluation-jobs/queue/stats")
    assert stats_after_queue.status_code == 200
    queue_stats_payload = stats_after_queue.json()
    assert queue_stats_payload["total"] == 1
    assert queue_stats_payload["by_status"]["draft"] == 0
    assert queue_stats_payload["by_status"]["queued"] == 1

    process_response = client.post("/evaluation-jobs/process-queue?wait=true&max_jobs=1")
    assert process_response.status_code == 200
    assert process_response.json()["processed_count"] == 1

    stats_after_process = client.get("/evaluation-jobs/queue/stats")
    assert stats_after_process.status_code == 200
    process_stats_payload = stats_after_process.json()
    assert process_stats_payload["total"] == 1
    assert process_stats_payload["by_status"]["queued"] == 0
    assert process_stats_payload["by_status"]["completed"] == 1


def test_evaluation_job_cancel_from_draft_and_queue_blocked(monkeypatch, tmp_path) -> None:
    db_path = tmp_path / "api_eval_jobs_cancel.duckdb"
    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(db_path))
    client = TestClient(app)

    create_response = client.post(
        "/evaluation-jobs",
        json={
            "input_path": "sample_test_cases.jsonl",
            "provider": "mock",
            "model_name": "mock-baseline",
            "evaluation_mode": "regression",
            "oracle_profile": "default",
            "repeat_count": 1,
            "limit": 1,
        },
    )
    assert create_response.status_code == 201
    job_id = create_response.json()["job_id"]

    cancel_response = client.post(
        f"/evaluation-jobs/{job_id}/cancel",
        json={"reason": "dataset selected by mistake"},
    )
    assert cancel_response.status_code == 200
    cancel_payload = cancel_response.json()
    assert cancel_payload["status"] == "canceled"
    assert "dataset selected by mistake" in (cancel_payload["failure_reason"] or "")
    assert cancel_payload["completed_at"] is not None

    queue_response = client.post(f"/evaluation-jobs/{job_id}/queue")
    assert queue_response.status_code == 409
    assert "cannot be queued" in queue_response.json()["detail"]

    process_response = client.post("/evaluation-jobs/process-queue?wait=true&max_jobs=5")
    assert process_response.status_code == 200
    process_payload = process_response.json()
    assert process_payload["processed_count"] == 0

    stats_response = client.get("/evaluation-jobs/queue/stats")
    assert stats_response.status_code == 200
    stats_payload = stats_response.json()
    assert stats_payload["by_status"]["canceled"] == 1


def test_evaluation_job_list_can_filter_by_status(monkeypatch, tmp_path) -> None:
    db_path = tmp_path / "api_eval_jobs_filter.duckdb"
    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(db_path))
    client = TestClient(app)

    first_create = client.post(
        "/evaluation-jobs",
        json={
            "input_path": "sample_test_cases.jsonl",
            "provider": "mock",
            "model_name": "mock-baseline",
            "evaluation_mode": "regression",
            "oracle_profile": "default",
            "repeat_count": 1,
            "limit": 1,
            "notes": "alpha-project",
        },
    )
    second_create = client.post(
        "/evaluation-jobs",
        json={
            "input_path": "sample_test_cases.jsonl",
            "provider": "mock",
            "model_name": "mock-baseline",
            "evaluation_mode": "regression",
            "oracle_profile": "default",
            "repeat_count": 1,
            "limit": 1,
            "notes": "beta-project",
        },
    )
    assert first_create.status_code == 201
    assert second_create.status_code == 201
    job_id_to_queue = first_create.json()["job_id"]

    queue_response = client.post(f"/evaluation-jobs/{job_id_to_queue}/queue")
    assert queue_response.status_code == 200

    queued_only_response = client.get("/evaluation-jobs?status=queued")
    assert queued_only_response.status_code == 200
    queued_payload = queued_only_response.json()
    assert queued_payload["total"] == 1
    assert queued_payload["items"][0]["job_id"] == job_id_to_queue
    assert queued_payload["items"][0]["status"] == "queued"

    draft_only_response = client.get("/evaluation-jobs?status=draft")
    assert draft_only_response.status_code == 200
    draft_payload = draft_only_response.json()
    assert draft_payload["total"] == 1
    assert draft_payload["items"][0]["status"] == "draft"

    all_page_one_response = client.get("/evaluation-jobs?limit=1&offset=0")
    assert all_page_one_response.status_code == 200
    all_page_one_payload = all_page_one_response.json()
    assert all_page_one_payload["total"] == 2
    assert all_page_one_payload["limit"] == 1
    assert all_page_one_payload["offset"] == 0
    assert len(all_page_one_payload["items"]) == 1

    all_page_two_response = client.get("/evaluation-jobs?limit=1&offset=1")
    assert all_page_two_response.status_code == 200
    all_page_two_payload = all_page_two_response.json()
    assert all_page_two_payload["total"] == 2
    assert all_page_two_payload["limit"] == 1
    assert all_page_two_payload["offset"] == 1
    assert len(all_page_two_payload["items"]) == 1

    created_asc_response = client.get("/evaluation-jobs?sort_by=created_at&sort_order=asc&limit=2&offset=0")
    assert created_asc_response.status_code == 200
    created_asc_payload = created_asc_response.json()
    assert created_asc_payload["total"] == 2
    assert created_asc_payload["items"][0]["job_id"] == first_create.json()["job_id"]

    updated_desc_response = client.get("/evaluation-jobs?sort_by=updated_at&sort_order=desc&limit=2&offset=0")
    assert updated_desc_response.status_code == 200
    updated_desc_payload = updated_desc_response.json()
    assert updated_desc_payload["total"] == 2
    assert updated_desc_payload["items"][0]["status"] == "queued"

    search_response = client.get("/evaluation-jobs?q=beta")
    assert search_response.status_code == 200
    search_payload = search_response.json()
    assert search_payload["total"] == 1
    assert search_payload["items"][0]["notes"] == "beta-project"


def test_evaluation_job_can_be_duplicated_as_new_draft(monkeypatch, tmp_path) -> None:
    db_path = tmp_path / "api_eval_jobs_duplicate.duckdb"
    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(db_path))
    client = TestClient(app)

    create_response = client.post(
        "/evaluation-jobs",
        json={
            "input_path": "sample_test_cases.jsonl",
            "provider": "mock",
            "model_name": "mock-baseline",
            "evaluation_mode": "regression",
            "oracle_profile": "default",
            "repeat_count": 2,
            "limit": 3,
            "notes": "duplicate-check",
        },
    )
    assert create_response.status_code == 201
    original = create_response.json()

    duplicate_response = client.post(f"/evaluation-jobs/{original['job_id']}/duplicate")
    assert duplicate_response.status_code == 201
    duplicated = duplicate_response.json()

    assert duplicated["job_id"] != original["job_id"]
    assert duplicated["status"] == "draft"
    assert duplicated["linked_run_id"] is None
    assert duplicated["input_path"] == original["input_path"]
    assert duplicated["provider"] == original["provider"]
    assert duplicated["model_name"] == original["model_name"]
    assert duplicated["evaluation_mode"] == original["evaluation_mode"]
    assert duplicated["oracle_profile"] == original["oracle_profile"]
    assert duplicated["repeat_count"] == original["repeat_count"]
    assert duplicated["limit"] == original["limit"]
    assert duplicated["notes"] == original["notes"]


def test_evaluation_job_retry_creates_new_queued_job(monkeypatch, tmp_path) -> None:
    db_path = tmp_path / "api_eval_jobs_retry.duckdb"
    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(db_path))
    client = TestClient(app)

    create_response = client.post(
        "/evaluation-jobs",
        json={
            "input_path": "sample_test_cases.jsonl",
            "provider": "mock",
            "model_name": "mock-baseline",
            "evaluation_mode": "regression",
            "oracle_profile": "default",
            "repeat_count": 1,
            "limit": 2,
            "notes": "retry-source",
        },
    )
    assert create_response.status_code == 201
    source_job = create_response.json()

    run_response = client.post(f"/evaluation-jobs/{source_job['job_id']}/run?wait=true")
    assert run_response.status_code == 200

    retry_response = client.post(
        f"/evaluation-jobs/{source_job['job_id']}/retry",
        json={"queue": True},
    )
    assert retry_response.status_code == 201
    retried = retry_response.json()
    assert retried["job_id"] != source_job["job_id"]
    assert retried["status"] == "queued"
    assert retried["linked_run_id"] is None
    assert retried["notes"] == source_job["notes"]
    assert retried["input_path"] == source_job["input_path"]


def test_evaluation_job_traces_can_filter_by_test_case_id(monkeypatch, tmp_path) -> None:
    db_path = tmp_path / "api_eval_jobs_trace_filter.duckdb"
    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(db_path))
    client = TestClient(app)

    create_response = client.post(
        "/evaluation-jobs",
        json={
            "input_path": "sample_test_cases.jsonl",
            "provider": "mock",
            "model_name": "mock-baseline",
            "evaluation_mode": "regression",
            "oracle_profile": "default",
            "repeat_count": 1,
            "limit": 4,
        },
    )
    assert create_response.status_code == 201
    job_id = create_response.json()["job_id"]

    run_response = client.post(f"/evaluation-jobs/{job_id}/run?wait=true")
    assert run_response.status_code == 200

    unfiltered_response = client.get(f"/evaluation-jobs/{job_id}/traces?limit=100&only_failed=false")
    assert unfiltered_response.status_code == 200
    unfiltered_payload = unfiltered_response.json()
    assert unfiltered_payload["total"] > 0
    target_test_case_id = unfiltered_payload["items"][0]["test_case_id"]

    filtered_response = client.get(
        f"/evaluation-jobs/{job_id}/traces?limit=100&only_failed=false&test_case_id={target_test_case_id}"
    )
    assert filtered_response.status_code == 200
    filtered_payload = filtered_response.json()
    assert filtered_payload["total"] > 0
    assert all(item["test_case_id"] == target_test_case_id for item in filtered_payload["items"])

    paged_filtered_response = client.get(
        f"/evaluation-jobs/{job_id}/traces?limit=1&offset=0&only_failed=false&test_case_id={target_test_case_id}"
    )
    assert paged_filtered_response.status_code == 200
    paged_filtered_payload = paged_filtered_response.json()
    assert paged_filtered_payload["limit"] == 1
    assert paged_filtered_payload["offset"] == 0
    assert paged_filtered_payload["total"] >= 1
    assert len(paged_filtered_payload["items"]) == 1


def test_evaluation_job_create_rejects_missing_dataset_path(monkeypatch, tmp_path) -> None:
    db_path = tmp_path / "api_eval_jobs_invalid_path.duckdb"
    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(db_path))
    client = TestClient(app)

    create_response = client.post(
        "/evaluation-jobs",
        json={
            "input_path": "does-not-exist.jsonl",
            "provider": "mock",
            "model_name": "mock-baseline",
            "evaluation_mode": "regression",
            "oracle_profile": "default",
            "repeat_count": 1,
        },
    )
    assert create_response.status_code == 400
    assert "Input file not found" in create_response.json()["detail"]


def test_evaluation_job_create_rejects_empty_local_model_name(monkeypatch, tmp_path) -> None:
    db_path = tmp_path / "api_eval_jobs_invalid_local_model.duckdb"
    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(db_path))
    client = TestClient(app)

    create_response = client.post(
        "/evaluation-jobs",
        json={
            "input_path": "sample_test_cases.jsonl",
            "provider": "local",
            "model_name": "   ",
            "evaluation_mode": "regression",
            "oracle_profile": "default",
            "repeat_count": 1,
        },
    )
    assert create_response.status_code == 422
    assert create_response.json()["detail"][0]["loc"] == ["body", "model_name"]


def test_evaluation_job_list_reports_attempt_outcomes(monkeypatch, tmp_path) -> None:
    db_path = tmp_path / "api_eval_jobs_attempt_outcomes.duckdb"
    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(db_path))
    client = TestClient(app)

    create_payload = {
        "input_path": "sample_test_cases.jsonl",
        "model_name": "mock-failing",
        "repeat_count": 2,
        "limit": 3,
    }
    create_response_1 = client.post("/evaluation-jobs", json=create_payload)
    assert create_response_1.status_code == 201
    job_id_1 = create_response_1.json()["job_id"]
    assert create_response_1.json()["status"] == "draft"

    create_response_2 = client.post("/evaluation-jobs", json=create_payload)
    assert create_response_2.status_code == 201
    job_id_2 = create_response_2.json()["job_id"]
    assert create_response_2.json()["status"] == "draft"

    run_response = client.post(f"/evaluation-jobs/{job_id_1}/run?wait=true")
    assert run_response.status_code == 200

    list_response = client.get("/evaluation-jobs")
    assert list_response.status_code == 200
    items_by_id = {item["job_id"]: item for item in list_response.json()["items"]}

    run_item = items_by_id[job_id_1]
    draft_item = items_by_id[job_id_2]

    assert run_item["attempts"] == 6
    assert isinstance(run_item["passed_attempts"], int)
    assert 0 <= run_item["passed_attempts"] <= 6
    assert draft_item["attempts"] is None
    assert draft_item["passed_attempts"] is None


def _wait_for_status(client: TestClient, job_id: str, statuses: set[str], timeout: float = 60.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = client.get(f"/evaluation-jobs/{job_id}").json()
        if job["status"] in statuses:
            return job
        time.sleep(0.05)
    raise AssertionError(f"job {job_id} did not reach {statuses}")


def test_run_and_queue_processing_return_202_and_execute_in_background(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(tmp_path / "async_jobs.duckdb"))
    client = TestClient(app)
    payload = {"input_path": "sample_test_cases.jsonl", "model_name": "mock-baseline", "limit": 3}
    job_id = client.post("/evaluation-jobs", json=payload).json()["job_id"]

    started = client.post(f"/evaluation-jobs/{job_id}/run")
    assert started.status_code == 202
    assert started.json()["status"] in {"queued", "running", "completed"}
    done = _wait_for_status(client, job_id, {"completed", "failed"})
    assert done["status"] == "completed" and done["linked_run_id"]
    assert client.get(f"/evaluation-jobs/{job_id}/summary").json()["report"]["total_test_cases"] == 3
    assert client.post(f"/evaluation-jobs/{job_id}/run").status_code == 409

    queued_ids = [client.post("/evaluation-jobs", json=payload).json()["job_id"] for _ in range(2)]
    for queued_id in queued_ids:
        client.post(f"/evaluation-jobs/{queued_id}/queue")
    scheduled = client.post("/evaluation-jobs/process-queue?max_jobs=5")
    assert scheduled.status_code == 202
    assert scheduled.json()["scheduled_count"] == 2 and set(scheduled.json()["job_ids"]) == set(queued_ids)
    # Scheduling an already-scheduled job again is harmless: the atomic claim lets one execution through.
    client.post(f"/evaluation-jobs/{queued_ids[0]}/run")
    for queued_id in queued_ids:
        assert _wait_for_status(client, queued_id, {"completed", "failed"})["status"] == "completed"
    runs = {client.get(f"/evaluation-jobs/{queued_id}").json()["linked_run_id"] for queued_id in queued_ids}
    assert len(runs) == 2


def test_running_job_reports_progress_and_stops_with_partial_evidence(monkeypatch, tmp_path) -> None:
    import threading
    from llm_reliability_analytics.runner.mock_client import MockLLMClient

    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(tmp_path / "stop_jobs.duckdb"))
    gate, calls, original = threading.Event(), [], MockLLMClient.generate

    def gated(self, prompt):
        calls.append(prompt)
        if len(calls) > 2:
            assert gate.wait(30)  # hold the third attempt until the stop request is in
        return original(self, prompt)

    monkeypatch.setattr(MockLLMClient, "generate", gated)
    client = TestClient(app)
    job_id = client.post("/evaluation-jobs", json={"input_path": "sample_test_cases.jsonl", "model_name": "mock-baseline",
                                                   "limit": 5, "repeat_count": 2}).json()["job_id"]
    try:
        assert client.post(f"/evaluation-jobs/{job_id}/run").status_code == 202
        deadline = time.monotonic() + 30
        while (job := client.get(f"/evaluation-jobs/{job_id}").json())["progress_done"] != 2:
            assert time.monotonic() < deadline, job
            time.sleep(0.02)
        assert job["status"] == "running" and job["progress_total"] == 10 and job["stop_requested"] is False
        stopping = client.post(f"/evaluation-jobs/{job_id}/cancel", json={"reason": "Wrong model."})
        assert stopping.status_code == 200 and stopping.json()["status"] == "running"
        assert client.get(f"/evaluation-jobs/{job_id}").json()["stop_requested"] is True
    finally:
        gate.set()
    done = _wait_for_status(client, job_id, {"canceled", "completed", "failed"})
    assert done["status"] == "canceled"
    assert "Wrong model." in done["failure_reason"] and "after 3 of 10 attempts" in done["failure_reason"]
    assert done["attempts"] == 3 and done["progress_done"] is None
    assert client.get(f"/evaluation-jobs/{job_id}/summary").json()["report"]["total_test_cases"] == 3


def test_running_job_outside_this_process_cannot_be_stopped(monkeypatch, tmp_path) -> None:
    from llm_reliability_analytics.storage.evaluation_job_repository import update_evaluation_job

    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(tmp_path / "foreign_running.duckdb"))
    client = TestClient(app)
    job_id = client.post("/evaluation-jobs", json={"input_path": "sample_test_cases.jsonl", "limit": 1}).json()["job_id"]
    update_evaluation_job(job_id, status="running", linked_run_id="elsewhere")
    response = client.post(f"/evaluation-jobs/{job_id}/cancel", json={"reason": "x"})
    assert response.status_code == 409 and "not executing in this API process" in response.json()["detail"]


def test_failed_cases_filter_by_error_type_and_category_matches_report_counts(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(tmp_path / "failed_filters.duckdb"))
    client = TestClient(app)
    job_id = client.post("/evaluation-jobs", json={"input_path": "data/raw/llm_eval_dataset_v2_300.jsonl",
                                                   "dataset_version": "v2.0-demo"}).json()["job_id"]
    assert client.post(f"/evaluation-jobs/{job_id}/run?wait=true").status_code == 200
    report = client.get(f"/evaluation-jobs/{job_id}/summary").json()["report"]
    assert len(report["error_distribution"]) > 1  # the mix this test is about
    for error_type, count in report["error_distribution"].items():
        page = client.get(f"/evaluation-jobs/{job_id}/failed-cases", params={"error_type": error_type, "limit": 500}).json()
        assert page["total"] == count and {item["error_type"] for item in page["items"]} == {error_type}
    for category in (item for item in report["category_reports"] if item["failed"]):
        page = client.get(f"/evaluation-jobs/{job_id}/failed-cases", params={"category": category["category"], "limit": 500}).json()
        assert page["total"] == category["failed"] and {item["category"] for item in page["items"]} == {category["category"]}


def test_shutdown_stops_the_running_job_and_leaves_scheduled_jobs_queued(monkeypatch, tmp_path) -> None:
    import threading
    from llm_reliability_analytics.runner.mock_client import MockLLMClient
    from llm_reliability_analytics.workflow import evaluation_jobs as workflow

    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(tmp_path / "shutdown.duckdb"))
    gate, calls, original = threading.Event(), [], MockLLMClient.generate

    def gated(self, prompt):
        calls.append(prompt)
        if len(calls) > 2:
            assert gate.wait(30)
        return original(self, prompt)

    monkeypatch.setattr(MockLLMClient, "generate", gated)
    client = TestClient(app)
    payload = {"input_path": "sample_test_cases.jsonl", "model_name": "mock-baseline", "limit": 5, "repeat_count": 2}
    running, waiting = (client.post("/evaluation-jobs", json=payload).json()["job_id"] for _ in range(2))
    try:
        client.post(f"/evaluation-jobs/{running}/run")
        client.post(f"/evaluation-jobs/{waiting}/run")
        deadline = time.monotonic() + 30
        while client.get(f"/evaluation-jobs/{running}").json()["progress_done"] != 2:
            assert time.monotonic() < deadline
            time.sleep(0.02)
        stopper = threading.Thread(target=workflow.stop_worker)  # what the API lifespan calls on exit
        stopper.start()
        time.sleep(0.1)
    finally:
        gate.set()
    stopper.join(timeout=30)
    assert not stopper.is_alive()
    stopped = client.get(f"/evaluation-jobs/{running}").json()
    assert stopped["status"] == "canceled" and "API shutting down." in stopped["failure_reason"] and stopped["attempts"] == 3
    left = client.get(f"/evaluation-jobs/{waiting}").json()
    assert left["status"] == "queued" and left["linked_run_id"] is None
    # A later start schedules on a fresh worker.
    assert client.post(f"/evaluation-jobs/{waiting}/run").status_code == 202
    assert _wait_for_status(client, waiting, {"completed", "failed"})["status"] == "completed"


def test_duplicate_with_another_model_keeps_snapshot_and_settings_comparable(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(tmp_path / "swap_model.duckdb"))
    client = TestClient(app)
    source = client.post("/evaluation-jobs", json={"input_path": "sample_test_cases.jsonl", "model_name": "mock-failing",
                                                   "limit": 4, "repeat_count": 2, "temperature": 0.3}).json()
    swapped = client.post(f"/evaluation-jobs/{source['job_id']}/duplicate", json={"provider": "mock", "model_name": "mock-baseline"})
    assert swapped.status_code == 201, swapped.text
    copy = swapped.json()
    assert (copy["model_name"], copy["source_job_id"], copy["status"]) == ("mock-baseline", source["job_id"], "draft")
    for key in ("dataset_sha256", "input_path", "dataset_version", "temperature", "repeat_count", "limit", "max_output_tokens"):
        assert copy[key] == source[key], key
    assert client.post(f"/evaluation-jobs/{source['job_id']}/duplicate", json={"provider": "mock", "model_name": "gpt-x"}).status_code == 400
    assert client.post(f"/evaluation-jobs/{source['job_id']}/duplicate").json()["model_name"] == "mock-failing"  # plain duplicate
    runs = []
    for job_id in (source["job_id"], copy["job_id"]):
        runs.append(client.post(f"/evaluation-jobs/{job_id}/run?wait=true").json()["job"]["linked_run_id"])
    from fastapi import FastAPI
    from llm_reliability_analytics.api.internal import router
    internal = FastAPI(); internal.include_router(router)
    compared = TestClient(internal).post("/internal/metrics/compare", json={"run_ids": runs})
    assert compared.status_code == 200, compared.text


def test_model_version_label_is_stored_on_the_run_copied_and_comparable(monkeypatch, tmp_path) -> None:
    from fastapi import FastAPI
    from llm_reliability_analytics.api.internal import router

    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(tmp_path / "model_version.duckdb"))
    client = TestClient(app)
    base = {"input_path": "sample_test_cases.jsonl", "limit": 3, "repeat_count": 2}
    labeled = client.post("/evaluation-jobs", json={**base, "model_version": " 0.01 "}).json()
    assert labeled["model_version"] == "0.01"
    assert client.post("/evaluation-jobs", json={**base, "model_version": "bad label!"}).status_code == 400
    assert client.post("/evaluation-jobs", json={**base, "model_version": "v" * 65}).status_code == 400
    assert client.post("/evaluation-jobs", json=base).json()["model_version"] == "n/a"
    bumped = client.post(f"/evaluation-jobs/{labeled['job_id']}/duplicate").json()
    assert bumped["model_version"] == "0.01"
    bumped = client.post(f"/evaluation-jobs/{labeled['job_id']}/duplicate", json={"model_version": "0.02"}).json()
    assert bumped["model_version"] == "0.02"
    runs = [client.post(f"/evaluation-jobs/{job['job_id']}/run?wait=true").json()["job"]["linked_run_id"] for job in (labeled, bumped)]
    conn = get_connection()
    stored = [conn.execute("SELECT model_version FROM test_runs WHERE id = ?", [run]).fetchone()[0] for run in runs]
    conn.close()
    assert stored == ["0.01", "0.02"]
    internal = FastAPI(); internal.include_router(router)
    compared = TestClient(internal).post("/internal/metrics/compare", json={"run_ids": runs})
    assert compared.status_code == 200, compared.text


def test_unusable_provider_fails_the_job_instead_of_scoring_every_attempt(monkeypatch, tmp_path) -> None:
    from llm_reliability_analytics.runner.llm_client import LLMConnectionError, LLMGeneration, LLMModelNotFoundError
    from llm_reliability_analytics.runner.openai_compatible_client import OpenAICompatibleClient

    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(tmp_path / "fatal_provider.duckdb"))
    client = TestClient(app)
    payload = {"provider": "openai_compatible", "input_path": "sample_test_cases.jsonl", "limit": 3, "repeat_count": 2}

    def missing(self, prompt, seed=None):
        raise LLMModelNotFoundError(f"Model '{self.model_name}' was not found at {self.base_url}.")

    monkeypatch.setattr(OpenAICompatibleClient, "generate_with_metadata", missing)
    typo = client.post("/evaluation-jobs", json={**payload, "model_name": "qwen2.5:typo"}).json()["job_id"]
    assert client.post(f"/evaluation-jobs/{typo}/run?wait=true").status_code == 404
    failed = client.get(f"/evaluation-jobs/{typo}").json()
    assert failed["status"] == "failed" and "qwen2.5:typo" in failed["failure_reason"] and failed["attempts"] is None

    calls = []

    def drops_after_two(self, prompt, seed=None):
        calls.append(prompt)
        if len(calls) > 2:
            raise LLMConnectionError("OpenAI-compatible endpoint is not reachable at http://127.0.0.1:9/v1.")
        return LLMGeneration(text="4")

    monkeypatch.setattr(OpenAICompatibleClient, "generate_with_metadata", drops_after_two)
    outage = client.post("/evaluation-jobs", json={**payload, "model_name": "m"}).json()["job_id"]
    assert client.post(f"/evaluation-jobs/{outage}/run?wait=true").status_code == 503
    job = client.get(f"/evaluation-jobs/{outage}").json()
    assert job["status"] == "failed" and "not reachable" in job["failure_reason"] and job["attempts"] == 2
    assert client.get(f"/evaluation-jobs/{outage}/summary").json()["report"]["total_test_cases"] == 2


def test_create_job_ignores_removed_client_metadata_fields(monkeypatch, tmp_path) -> None:
    db_path = tmp_path / "api_eval_jobs_legacy_fields.duckdb"
    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(db_path))
    client = TestClient(app)

    response = client.post(
        "/evaluation-jobs",
        json={"submitted_by": "qa", "team_name": "t", "client_name": "c", "project_name": "p", "limit": 1},
    )
    assert response.status_code == 201
    payload = response.json()
    for field in ("submitted_by", "team_name", "client_name", "project_name"):
        assert field not in payload


def test_a_rejected_dataset_names_the_rows(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(tmp_path / "rejected.duckdb"))
    dataset = tmp_path / "own.jsonl"
    dataset.write_text('{"prompt": "p", "expected_answer": "a"}\n' * 12)
    config = tmp_path / "llmrel.yaml"
    config.write_text("version: 1\ntargets: [{id: m, provider: mock, model: mock-baseline}]\ndatasets: [{id: own, path: own.jsonl}]\n")
    monkeypatch.setenv("LLM_RELIABILITY_CONFIG", str(config))
    response = TestClient(app).post("/evaluation-jobs", json={"input_path": str(dataset), "target_id": "m"})
    assert response.status_code == 400
    lines = response.json()["detail"].split("\n")
    assert lines[0] == "Dataset must contain valid cases only (12 invalid rows)."
    assert lines[1] == "Line 1: category: Field required; oracle_type: Field required"
    assert len(lines) == 12 and lines[-1] == "... and 2 more"


def test_a_request_cannot_read_other_files_of_the_server(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(tmp_path / "files.duckdb"))
    client, missing = TestClient(app), str(tmp_path / "missing.jsonl")
    (tmp_path / "private.jsonl").write_text('{"id": "1", "category": "x", "prompt": "p", "expected_answer": "a", "oracle_type": "exact_match"}\n')
    inside = os.path.relpath(tmp_path / "private.jsonl", RAW_DATA_DIR)  # climbs out of the data folder
    for path in (str(tmp_path / "private.jsonl"), inside, missing):
        for url, body in (("/evaluation-jobs", {}), ("/studies", {"candidates": [{"model_name": "mock-baseline"}, {"model_name": "mock-noisy"}]}),
                          ("/test-sets", {"name": "Taken", "based_on": 0})):
            response = client.post(url, json={"input_path": path, **body})
            assert (response.status_code, response.json()["detail"].split(".jsonl")[0]) == (400, f"Input file not found: {path.removesuffix('.jsonl')}"), url
    assert client.post("/evaluation-jobs", json={"input_path": "sample_test_cases.jsonl"}).status_code == 201


def test_the_job_list_leaves_out_the_frozen_cases(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(tmp_path / "light.duckdb"))
    client = TestClient(app)
    job = client.post("/evaluation-jobs", json={"input_path": "sample_test_cases.jsonl"}).json()
    [listed] = client.get("/evaluation-jobs").json()["items"]
    assert "dataset_snapshot" not in listed and listed["dataset_sha256"] == job["dataset_sha256"]
    assert [item.dataset_snapshot for item in list_evaluation_jobs()] == [[]]
    assert len(client.get(f"/evaluation-jobs/{job['job_id']}").json()["dataset_snapshot"]) == 20


def test_runs_that_wait_share_the_one_worker(monkeypatch, tmp_path) -> None:
    from llm_reliability_analytics.runner.mock_client import MockLLMClient

    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(tmp_path / "together.duckdb"))
    client, active, most = TestClient(app), [], []
    original = MockLLMClient.generate_with_metadata

    def generate(self, prompt, seed=None):
        active.append(self)
        most.append(len({id(item) for item in active}))
        time.sleep(0.005)
        try:
            return original(self, prompt, seed)
        finally:
            active.remove(self)

    monkeypatch.setattr(MockLLMClient, "generate_with_metadata", generate)
    first, second, third = (client.post("/evaluation-jobs", json={"limit": 5}).json()["job_id"] for _ in range(3))
    client.post(f"/evaluation-jobs/{third}/queue")
    with ThreadPoolExecutor(3) as pool:
        answers = list(pool.map(client.post, [f"/evaluation-jobs/{first}/run?wait=true", f"/evaluation-jobs/{second}/run?wait=true",
                                              "/evaluation-jobs/process-queue?wait=true"]))
    assert [answer.status_code for answer in answers] == [200, 200, 200] and answers[2].json()["processed_count"] == 1
    assert {client.get(f"/evaluation-jobs/{job}").json()["status"] for job in (first, second, third)} == {"completed"}
    assert max(most) == 1
