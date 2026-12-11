from __future__ import annotations

import pytest

from llm_reliability_analytics.models.domain import TestCase as DomainTestCase
from llm_reliability_analytics.runner.llm_client import BaseLLMClient, LLMConnectionError
from llm_reliability_analytics.storage.db import get_connection
from llm_reliability_analytics.storage.duckdb_store import fetch_results_for_run
from llm_reliability_analytics.storage.trace_repository import fetch_traces
from llm_reliability_analytics.workflow import service


def _sample_cases() -> list[DomainTestCase]:
    return [
        DomainTestCase(
            id="case-1",
            category="math",
            difficulty="easy",
            prompt="What is 2 + 2?",
            expected_answer="4",
            oracle_type="exact_match",
            metadata={},
        ),
        DomainTestCase(
            id="case-2",
            category="factual",
            difficulty="easy",
            prompt="What is the capital of Japan?",
            expected_answer="Tokyo",
            oracle_type="exact_match",
            metadata={},
        ),
        DomainTestCase(
            id="case-3",
            category="factual",
            difficulty="easy",
            prompt="What is the capital of France?",
            expected_answer="Paris",
            oracle_type="exact_match",
            metadata={},
        ),
    ]


def test_attempts_are_persisted_before_on_attempt_callback(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(tmp_path / "incremental.duckdb"))

    observed: list[tuple[int, int, int, int, str]] = []

    def on_attempt(done: int, total: int) -> bool:
        conn = get_connection()
        try:
            result_count = conn.execute("SELECT COUNT(*) FROM test_results").fetchone()[0]
            trace_count = conn.execute("SELECT COUNT(*) FROM evaluation_traces").fetchone()[0]
            run_status = conn.execute("SELECT status FROM test_runs").fetchone()[0]
        finally:
            conn.close()
        observed.append((done, total, result_count, trace_count, run_status))
        return True

    outcome = service.run_batch_workflow(
        input_path="inline://incremental-test",
        run_name="incremental-check",
        prepared_cases=_sample_cases(),
        provider="mock",
        run_mode="mock",
        on_attempt=on_attempt,
    )

    assert observed == [
        (1, 3, 1, 1, "running"),
        (2, 3, 2, 2, "running"),
        (3, 3, 3, 3, "running"),
    ]

    stored_results = fetch_results_for_run(outcome.run_id)
    stored_traces = fetch_traces(run_id=outcome.run_id)
    assert len(stored_results) == 3
    assert len(stored_traces) == 3
    assert all(r.latency_source == "mock_simulated" for r in stored_results)

    conn = get_connection()
    try:
        final_status = conn.execute(
            "SELECT status FROM test_runs WHERE id = ?", [outcome.run_id]
        ).fetchone()[0]
    finally:
        conn.close()
    assert final_status == "completed"


def test_mid_run_crash_preserves_completed_attempt_score_and_trace(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(tmp_path / "crash.duckdb"))

    class _SimulatedCrash(BaseException):
        pass

    class _CrashingClient(BaseLLMClient):
        def __init__(self) -> None:
            self.calls = 0

        def generate(self, prompt: str) -> str:
            self.calls += 1
            if self.calls == 2:
                raise _SimulatedCrash("simulated mid-run crash on attempt 2")
            return "4"

    monkeypatch.setattr(service, "build_llm_client", lambda **kwargs: _CrashingClient())

    with pytest.raises(_SimulatedCrash, match="simulated mid-run crash on attempt 2"):
        service.run_batch_workflow(
            input_path="inline://crash-test",
            run_name="crash-check",
            prepared_cases=_sample_cases()[:2],
            provider="mock",
            run_mode="mock",
        )

    conn = get_connection()
    try:
        run_id, status = conn.execute("SELECT id, status FROM test_runs").fetchone()
    finally:
        conn.close()

    assert status == "failed"

    stored_results = fetch_results_for_run(run_id)
    assert len(stored_results) == 1
    assert stored_results[0].test_case_id == "case-1"
    assert stored_results[0].is_correct is True
    assert stored_results[0].score == 1.0
    assert stored_results[0].actual_answer == "4"
    assert stored_results[0].latency_source == "mock_simulated"

    stored_traces = fetch_traces(run_id=run_id)
    assert len(stored_traces) == 1
    assert stored_traces[0]["test_case_id"] == "case-1"
    assert stored_traces[0]["is_correct"] is True
    assert stored_traces[0]["score"] == 1.0


def test_fatal_provider_abort_preserves_completed_attempt_without_duplicates(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(tmp_path / "abort.duckdb"))

    class _AbortingClient(BaseLLMClient):
        def __init__(self) -> None:
            self.calls = 0

        def generate(self, prompt: str) -> str:
            self.calls += 1
            if self.calls == 2:
                raise LLMConnectionError("provider disconnected on attempt 2")
            return "4"

    monkeypatch.setattr(service, "build_llm_client", lambda **kwargs: _AbortingClient())

    with pytest.raises(LLMConnectionError, match="provider disconnected on attempt 2"):
        service.run_batch_workflow(
            input_path="inline://abort-test",
            run_name="abort-check",
            prepared_cases=_sample_cases()[:2],
            provider="mock",
            run_mode="mock",
        )

    conn = get_connection()
    try:
        run_id, status = conn.execute("SELECT id, status FROM test_runs").fetchone()
    finally:
        conn.close()

    assert status == "failed"

    stored_results = fetch_results_for_run(run_id)
    assert len(stored_results) == 1
    assert stored_results[0].test_case_id == "case-1"
    assert stored_results[0].is_correct is True
    assert stored_results[0].score == 1.0

    stored_traces = fetch_traces(run_id=run_id)
    assert len(stored_traces) == 1
    assert stored_traces[0]["test_case_id"] == "case-1"
