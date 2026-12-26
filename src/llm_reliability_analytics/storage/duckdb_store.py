"""Domain-oriented DuckDB storage helpers.

DuckDB is a good fit here because reliability evaluation is analytical:
- We run local, read-heavy aggregate queries over many results.
- We want SQL without operating a separate database server.
- A single local DB file keeps experiments reproducible and portable.
"""

import json
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from llm_reliability_analytics.models.domain import (
    EvaluationMode,
    RunStatus,
    TestResult,
    TestRun,
)
from llm_reliability_analytics.storage.db import get_connection, initialize_database, initialize_schema, transaction_connection


def initialize_storage_schema() -> None:
    initialize_database()


def create_test_run(
    name: str,
    model_name: str,
    provider: str = "local",
    model_version: str = "n/a",
    dataset_version: str = "v1",
    evaluation_mode: str = EvaluationMode.REGRESSION.value,
    created_at: datetime | None = None,
    temperature: float = 0.0,
    max_output_tokens: int = 128,
    repeat_count: int = 1,
    mode: str = "mock",
    notes: str = "",
    metadata: dict[str, Any] | None = None,
    run_id: str | None = None,
    connection=None,
) -> TestRun:
    if connection is None:
        initialize_schema()
    resolved_created_at = created_at or datetime.now(timezone.utc)
    run = TestRun(
        id=run_id or str(uuid4()),
        name=name,
        model_name=model_name,
        provider=provider,
        model_version=model_version,
        dataset_version=dataset_version,
        evaluation_mode=evaluation_mode,
        created_at=resolved_created_at,
        temperature=temperature,
        max_output_tokens=max(1, int(max_output_tokens)),
        repeat_count=max(1, int(repeat_count)),
        mode=mode,
        notes=notes,
        status=RunStatus.RUNNING,
        started_at=resolved_created_at,
        finished_at=None,
        metadata=metadata or {},
    )

    conn = connection if connection is not None else get_connection()
    conn.execute(
        """
        INSERT INTO test_runs (
            id,
            name,
            model_name,
            provider,
            model_version,
            dataset_version,
            evaluation_mode,
            created_at,
            temperature,
            max_output_tokens,
            repeat_count,
            mode,
            notes,
            status,
            started_at,
            finished_at,
            metadata
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
        """,
        [
            run.id,
            run.name,
            run.model_name,
            run.provider,
            run.model_version,
            run.dataset_version,
            run.evaluation_mode.value,
            run.created_at,
            run.temperature,
            run.max_output_tokens,
            run.repeat_count,
            run.mode,
            run.notes,
            run.status.value,
            run.started_at,
            run.finished_at,
            json.dumps(run.metadata),
        ],
    )
    if connection is None:
        conn.close()
    return run


def store_run_fingerprint(run_id: str, fingerprint: dict[str, Any]) -> None:
    """Adds one key to the run metadata; read-modify-write keeps every other value, nulls included."""
    conn = get_connection()
    try:
        row = conn.execute("SELECT metadata FROM test_runs WHERE id = ?", [run_id]).fetchone()
        if row is not None:
            metadata = {**json.loads(row[0] or "{}"), "fingerprint": fingerprint}
            conn.execute("UPDATE test_runs SET metadata = ? WHERE id = ?", [json.dumps(metadata), run_id])
    finally:
        conn.close()


def fetch_run_row(run_id: str) -> dict[str, Any] | None:
    conn = get_connection()
    try:
        cursor = conn.execute("SELECT * FROM test_runs WHERE id = ?", [run_id])
        row = cursor.fetchone()
        return None if row is None else dict(zip([column[0] for column in cursor.description], row))
    finally:
        conn.close()


def fetch_run_metadata(run_id: str) -> dict[str, Any]:
    initialize_schema()
    conn = get_connection()
    try:
        row = conn.execute("SELECT metadata FROM test_runs WHERE id = ?", [run_id]).fetchone()
    finally:
        conn.close()
    return json.loads(row[0] or "{}") if row is not None else {}


def attach_target_results(results: list[TestResult]) -> None:
    """Adds the raw target responses, which other reads leave out because of their size."""
    conn = get_connection()
    try:
        rows = conn.execute("SELECT test_case_id, attempt_index, target_result_json FROM test_results WHERE run_id = ?", [results[0].run_id]).fetchall()
    finally:
        conn.close()
    stored = {(case_id, attempt): text for case_id, attempt, text in rows}
    for result in results:
        result.target_result_json = stored[result.test_case_id, result.attempt_index]


def fetch_sources(run_id: str) -> list[tuple[str, Any]]:
    """Case id and the sources in the reply of every attempt; None when the reply listed none."""
    conn = get_connection()
    try:
        rows = conn.execute("SELECT test_case_id, json_extract(target_result_json, '$.contexts') FROM test_results WHERE run_id = ?", [run_id]).fetchall()
    finally:
        conn.close()
    return [(case_id, json.loads(sources) if sources else None) for case_id, sources in rows]


def insert_batch_results(results: list[TestResult], *, finalize: bool = True) -> int:
    if not results:
        return 0

    if finalize:  # single attempts of a running job arrive here; the run already prepared the schema
        initialize_schema()
    run_id = results[0].run_id
    created_at = datetime.now(timezone.utc)
    with transaction_connection() as conn:

        rows = [
            (
                result.run_id,
                result.test_case_id,
                result.attempt_index,
                result.dataset_version,
                result.category,
                result.test_source,
                result.prompt,
                result.expected_answer,
                result.oracle_type,
                result.normalized_output,
                result.actual_answer,
                result.expected_answer_normalized,
                result.is_correct,
                result.score,
                result.latency_ms,
                result.latency_source,
                result.error_type,
                result.explanation,
                result.oracle_details_json,
                result.target_result_json,
                created_at,
            )
            for result in results
        ]
        conn.executemany(
            """
            INSERT OR REPLACE INTO test_results (
                run_id,
                test_case_id,
                attempt_index,
                dataset_version,
                category,
                test_source,
                prompt,
                expected_answer,
                oracle_type,
                normalized_output,
                actual_answer,
                expected_answer_normalized,
                is_correct,
                score,
                latency_ms,
                latency_source,
                error_type,
                explanation,
                oracle_details_json,
                target_result_json,
                created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            rows,
        )

        if finalize:
            conn.execute(
                """
                UPDATE test_runs
                SET status = ?, finished_at = ?
                WHERE id = ?;
                """,
                [RunStatus.COMPLETED.value, datetime.now(timezone.utc), run_id],
            )
    return len(rows)


def fetch_results_for_run(run_id: str) -> list[TestResult]:
    initialize_schema()
    conn = get_connection()
    rows = conn.execute(
        """
        SELECT
            r.run_id,
            r.test_case_id,
            r.attempt_index,
            r.dataset_version,
            r.category,
            r.test_source,
            r.prompt,
            r.expected_answer,
            r.oracle_type,
            r.normalized_output,
            r.actual_answer,
            r.expected_answer_normalized,
            r.is_correct,
            r.score,
            r.latency_ms,
            r.latency_source,
            r.error_type,
            r.explanation,
            r.oracle_details_json
        FROM test_results r
        WHERE r.run_id = ?
        ORDER BY r.test_case_id, r.attempt_index;
        """,
        [run_id],
    ).fetchall()
    conn.close()

    return [
        TestResult(
            run_id=row[0],
            test_case_id=row[1],
            attempt_index=int(row[2]),
            dataset_version=row[3],
            category=row[4],
            test_source=row[5],
            prompt=row[6],
            expected_answer=row[7],
            oracle_type=row[8],
            normalized_output=row[9],
            actual_answer=row[10],
            expected_answer_normalized=row[11],
            is_correct=bool(row[12]),
            score=float(row[13]),
            latency_ms=float(row[14]),
            latency_source=row[15] or "measured",
            error_type=row[16],
            explanation=row[17],
            oracle_details_json=row[18],
        )
        for row in rows
    ]


def fetch_attempt_counts(run_ids: list[str]) -> dict[str, tuple[int, int]]:
    """Map run_id -> (attempts, passed attempts) with one grouped query."""
    if not run_ids:
        return {}

    initialize_schema()
    conn = get_connection()
    try:
        placeholders = ", ".join(["?"] * len(run_ids))
        rows = conn.execute(
            f"SELECT run_id, count(*), count(*) FILTER (WHERE is_correct) FROM test_results WHERE run_id IN ({placeholders}) GROUP BY run_id",
            run_ids,
        ).fetchall()
        return {row[0]: (int(row[1]), int(row[2])) for row in rows}
    finally:
        conn.close()
