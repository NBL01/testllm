from datetime import datetime, timezone

import duckdb

from llm_reliability_analytics.models.domain import TestResult as DomainTestResult
from llm_reliability_analytics.storage.db import get_connection
from llm_reliability_analytics.storage.duckdb_store import (
    create_test_run,
    fetch_results_for_run,
    fetch_run_row,
    initialize_storage_schema,
    insert_batch_results,
)
from llm_reliability_analytics.storage.trace_repository import fetch_traces_page


def test_initialize_storage_schema_creates_required_tables(monkeypatch, tmp_path) -> None:
    db_path = tmp_path / "storage_test.duckdb"
    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(db_path))

    initialize_storage_schema()
    conn = get_connection()
    rows = conn.execute("SELECT table_name FROM information_schema.tables WHERE table_schema = 'main' ORDER BY table_name").fetchall()
    conn.close()

    assert [row[0] for row in rows] == ["connections", "evaluation_jobs", "test_results", "test_runs", "test_sets"]


def test_old_database_keeps_retired_columns_and_accepts_new_attempts(monkeypatch, tmp_path) -> None:
    db_path = tmp_path / "old_columns.duckdb"
    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(db_path))
    initialize_storage_schema()
    run = create_test_run(name="run", model_name="mock")
    old = DomainTestResult(run_id=run.id, test_case_id="old", actual_answer="A", normalized_output="a", is_correct=True, score=1.0, latency_ms=1.0)
    insert_batch_results([old])
    conn = duckdb.connect(str(db_path))
    conn.execute("ALTER TABLE test_results ADD COLUMN raw_output TEXT DEFAULT 'A'")
    conn.execute("ALTER TABLE test_results ALTER COLUMN raw_output DROP DEFAULT")
    conn.execute("ALTER TABLE evaluation_jobs ADD COLUMN team_name TEXT")
    conn.close()

    insert_batch_results([old.model_copy(update={"test_case_id": "new", "actual_answer": "B", "normalized_output": "b"})])

    assert [(r.test_case_id, r.raw_output, r.normalized_answer) for r in fetch_results_for_run(run.id)] == [("new", "B", "b"), ("old", "A", "a")]
    conn = get_connection()
    assert conn.execute("SELECT test_case_id, raw_output FROM test_results ORDER BY 1").fetchall() == [("new", None), ("old", "A")]
    assert conn.execute("SELECT COUNT(team_name) FROM evaluation_jobs").fetchone()[0] == 0
    conn.close()


def test_create_run_insert_results_and_fetch_run(monkeypatch, tmp_path) -> None:
    db_path = tmp_path / "workflow_test.duckdb"
    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(db_path))

    initialize_storage_schema()
    run = create_test_run(name="demo-run", model_name="mock-llm-v1")
    assert run.name == "demo-run"
    assert run.model_name == "mock-llm-v1"
    assert run.dataset_version == "v1"

    results = [
        DomainTestResult(
            run_id=run.id,
            test_case_id="case-1",
            category="math",
            actual_answer="4",
            is_correct=True,
            score=1.0,
            latency_ms=100.0,
            error_type=None,
        ),
        DomainTestResult(
            run_id=run.id,
            test_case_id="case-2",
            category="factual",
            actual_answer="Lyon",
            is_correct=False,
            score=0.0,
            latency_ms=300.0,
            error_type="wrong_answer",
        ),
    ]
    inserted_results = insert_batch_results(results)
    assert inserted_results == 2

    assert [(r.test_case_id, r.is_correct, r.error_type) for r in fetch_results_for_run(run.id)] == [
        ("case-1", True, None), ("case-2", False, "wrong_answer")]
    stored = fetch_run_row(run.id)
    assert (stored["name"], stored["dataset_version"], stored["status"]) == ("demo-run", "v1", "completed")
    assert fetch_run_row("unknown") is None


def test_old_database_moves_evidence_into_results_and_keeps_its_retired_tables(monkeypatch, tmp_path) -> None:
    db_path = tmp_path / "old.duckdb"
    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(db_path))
    initialize_storage_schema()
    run = create_test_run(name="old-run", model_name="mock-old")
    insert_batch_results([
        DomainTestResult(run_id=run.id, test_case_id=case, category="math", actual_answer="4", is_correct=True, score=1.0,
                         latency_ms=1.0, expected_answer=expected, oracle_type=oracle)
        for case, expected, oracle in [("early", "own", "regex_match"), ("late", None, None)]
    ])
    conn = duckdb.connect(str(db_path))
    conn.execute("ALTER TABLE test_results DROP COLUMN created_at")
    conn.execute("ALTER TABLE test_runs ADD COLUMN run_group_id TEXT")
    conn.execute("UPDATE test_runs SET run_group_id = 'group-a'")
    conn.execute("ALTER TABLE test_runs ALTER COLUMN run_group_id SET NOT NULL")
    conn.execute("CREATE TABLE evaluation_traces (run_id TEXT, test_case_id TEXT, attempt_index INTEGER, created_at TIMESTAMPTZ)")
    conn.execute("INSERT INTO evaluation_traces VALUES (?, 'early', 1, '2026-01-01 10:00:00+00'), (?, 'late', 1, '2026-01-01 11:00:00+00')", [run.id, run.id])
    conn.execute("CREATE TABLE test_cases (test_case_id TEXT, expected_answer TEXT, oracle_type TEXT)")
    conn.execute("INSERT INTO test_cases VALUES ('early', 'edited later', 'exact_match'), ('late', '4', 'exact_match')")
    conn.close()

    for _ in range(2):
        initialize_storage_schema()
        _, traces = fetch_traces_page(run_id=run.id)
        assert [(t["test_case_id"], t["created_at"], t["expected_answer"], t["oracle_type"]) for t in traces] == [
            ("late", datetime(2026, 1, 1, 11, tzinfo=timezone.utc), "4", "exact_match"),
            ("early", datetime(2026, 1, 1, 10, tzinfo=timezone.utc), "own", "regex_match"),
        ]
    create_test_run(name="new-run", model_name="mock-new")
    conn = get_connection()
    assert conn.execute("SELECT COUNT(*) FROM evaluation_traces").fetchone()[0] == 2
    assert conn.execute("SELECT COUNT(*) FROM test_cases").fetchone()[0] == 2
    assert conn.execute("SELECT name, run_group_id FROM test_runs ORDER BY name").fetchall() == [("new-run", None), ("old-run", "group-a")]
    conn.close()


def test_old_database_with_an_unknown_test_cases_shape_still_opens(monkeypatch, tmp_path) -> None:
    db_path = tmp_path / "legacy.duckdb"
    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(db_path))
    conn = duckdb.connect(str(db_path))
    conn.execute("CREATE TABLE test_cases (batch_id TEXT, case_id TEXT, prompt TEXT)")
    conn.execute("CREATE TABLE test_results (run_id TEXT, test_case_id TEXT, attempt_index INTEGER, is_correct BOOLEAN)")
    conn.execute("INSERT INTO test_results VALUES ('r', 'c', 1, TRUE)")
    conn.close()

    initialize_storage_schema()

    total, traces = fetch_traces_page(run_id="r")
    assert (total, traces[0]["created_at"], traces[0]["expected_answer"]) == (1, None, None)


def test_insert_batch_results_stores_each_attempt_separately(monkeypatch, tmp_path) -> None:
    db_path = tmp_path / "attempts_schema.duckdb"
    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(db_path))
    initialize_storage_schema()

    run = create_test_run(name="repeat-run", model_name="mock-v3")
    inserted_results = insert_batch_results(
        [
            DomainTestResult(
                run_id=run.id,
                test_case_id="case-repeat-1",
                attempt_index=1,
                category="math",
                actual_answer="4",
                is_correct=True,
                score=1.0,
                latency_ms=100.0,
                error_type=None,
            ),
            DomainTestResult(
                run_id=run.id,
                test_case_id="case-repeat-1",
                attempt_index=2,
                category="math",
                actual_answer="5",
                is_correct=False,
                score=0.0,
                latency_ms=120.0,
                error_type="wrong_answer",
            ),
        ]
    )
    assert inserted_results == 2

    stored_results = fetch_results_for_run(run.id)
    assert len(stored_results) == 2
    assert [result.attempt_index for result in stored_results] == [1, 2]


def test_connects_racing_the_last_close_and_checkpoint_succeed(monkeypatch, tmp_path) -> None:
    """Concurrent API reads must not 500 while a run's writing connection closes."""
    import threading

    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(tmp_path / "race.duckdb"))
    initialize_storage_schema()
    readers, rounds, errors = 6, 20, []
    start, done = threading.Barrier(readers + 1), threading.Barrier(readers + 1)

    def read() -> None:
        for _ in range(rounds):
            start.wait()
            try:
                conn = get_connection()
                conn.execute("SELECT count(*) FROM test_runs").fetchone()
                conn.close()
            except duckdb.Error as exc:
                errors.append(str(exc))
            done.wait()

    def write() -> None:
        for _ in range(rounds):
            conn = get_connection()
            conn.execute("CREATE TABLE IF NOT EXISTS ballast (i INTEGER, s TEXT)")
            conn.execute("INSERT INTO ballast SELECT range, repeat('x', 100) FROM range(5000)")
            start.wait()  # readers connect while this last connection closes and checkpoints
            conn.close()
            done.wait()

    threads = [threading.Thread(target=read) for _ in range(readers)] + [threading.Thread(target=write)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=120)
    assert errors == []


def test_schema_is_checked_once_per_database_file(monkeypatch, tmp_path) -> None:
    from llm_reliability_analytics.storage import db

    checks = []
    full_check = db.initialize_database
    monkeypatch.setattr(db, "initialize_database", lambda: (checks.append(1), full_check()))
    first, second = tmp_path / "first.duckdb", tmp_path / "second.duckdb"
    for path in (first, first, second, first):
        monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(path))
        db.initialize_schema()
    assert len(checks) == 3  # each switch to another file is a new check

    first.rename(tmp_path / "moved.duckdb")
    db.initialize_schema()
    assert len(checks) == 4 and first.exists()
