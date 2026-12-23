"""Attempt evidence for review, read from the stored results."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any, NotRequired, TypedDict

from llm_reliability_analytics.storage.db import get_connection, initialize_schema


class TraceEvidence(TypedDict):
    trace_id: str
    run_id: str
    test_case_id: str
    attempt_index: int
    prompt: str | None
    raw_output: str | None
    normalized_output: str | None
    category: str | None
    test_source: str | None
    oracle_type: str | None
    score: float
    is_correct: bool
    error_type: str | None
    explanation: str | None
    created_at: datetime | None
    expected_answer: str | None
    oracle_details: dict[str, Any]
    oracle_config: dict[str, Any] | None
    target_result: NotRequired[dict[str, Any] | None]


def _parse_oracle_details(value: str | None) -> dict[str, Any]:
    try:
        parsed = json.loads(value) if value else {}
    except (ValueError, TypeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def fetch_traces_page(
    run_id: str | None = None,
    category: str | None = None,
    test_case_id: str | None = None,
    only_failed: bool = False,
    max_rows: int = 500,
    offset: int = 0,
    include_target_result: bool = False,
) -> tuple[int, list[TraceEvidence]]:
    initialize_schema()
    conn = get_connection()
    conditions: list[str] = []
    params: list[Any] = []

    if run_id:
        conditions.append("run_id = ?")
        params.append(run_id)
    if category:
        conditions.append("category = ?")
        params.append(category)
    if test_case_id:
        conditions.append("test_case_id = ?")
        params.append(test_case_id)
    if only_failed:
        conditions.append("is_correct = FALSE")

    where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    extra_column = ", target_result_json" if include_target_result else ""
    total_row = conn.execute(
        f"SELECT COUNT(*) FROM test_results {where_clause};",
        params,
    ).fetchone()
    total = int((total_row or [0])[0] or 0)

    effective_offset = max(0, int(offset))
    rows = conn.execute(
        f"""
        SELECT
            run_id || ':' || test_case_id || ':' || attempt_index,
            run_id,
            test_case_id,
            attempt_index,
            prompt,
            actual_answer,
            normalized_output,
            category,
            test_source,
            oracle_type,
            score,
            is_correct,
            error_type,
            explanation,
            created_at,
            expected_answer,
            oracle_details_json{extra_column}
        FROM test_results
        {where_clause}
        ORDER BY created_at DESC, run_id, test_case_id, attempt_index
        LIMIT ? OFFSET ?;
        """,
        [*params, max_rows, effective_offset],
    ).fetchall()
    conn.close()

    items: list[TraceEvidence] = []
    for row in rows:
        details = _parse_oracle_details(row[16])
        config = details.get("input_config")
        items.append({
            "trace_id": row[0],
            "run_id": row[1],
            "test_case_id": row[2],
            "attempt_index": row[3],
            "prompt": row[4],
            "raw_output": row[5],
            "normalized_output": row[6],
            "category": row[7],
            "test_source": row[8],
            "oracle_type": row[9],
            "score": float(row[10] or 0.0),
            "is_correct": bool(row[11]),
            "error_type": row[12],
            "explanation": row[13],
            "created_at": row[14],
            "expected_answer": row[15],
            "oracle_details": details,
            "oracle_config": config if isinstance(config, dict) else None,
        })
        if include_target_result:
            items[-1]["target_result"] = _parse_oracle_details(row[17]) or None
    return total, items
