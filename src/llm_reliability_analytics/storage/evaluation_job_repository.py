"""Repository for product-level evaluation jobs."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from llm_reliability_analytics.models.config import (
    DEFAULT_MAX_TOKENS,
    DEFAULT_TIMEOUT_SECONDS,
    MaxOutputTokens,
    Provider,
    RepeatCount,
    Seed,
    Settings,
    Temperature,
    TimeoutSeconds,
    TopP,
)
from llm_reliability_analytics.storage.db import get_connection, initialize_schema

EvaluationJobStatus = Literal["draft", "queued", "running", "completed", "failed", "canceled"]


class EvaluationJob(BaseModel):
    job_id: str
    status: EvaluationJobStatus = "draft"
    input_path: str = "sample_test_cases.jsonl"
    provider: str = "mock"
    model_name: str = "mock-baseline"
    dataset_version: str | None = None
    evaluation_mode: str = "regression"
    oracle_profile: str = "default"
    temperature: float = 0.0
    max_output_tokens: int = Field(default=128, ge=1)
    timeout_seconds: float = Field(default=30.0, ge=1.0)
    repeat_count: int = Field(default=1, ge=1)
    limit: int | None = Field(default=None, ge=1)
    notes: str = ""
    linked_run_id: str | None = None
    failure_reason: str | None = None
    dataset_sha256: str = ""
    dataset_snapshot: list[dict] = Field(default_factory=list)
    source_job_id: str | None = None
    queued_at: datetime | None = None
    model_version: str = "n/a"
    target_id: str | None = None
    seed: int = 42
    top_p: float | None = None
    study_id: str | None = None
    settings: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
    started_at: datetime | None = None
    completed_at: datetime | None = None
    updated_at: datetime


class EvaluationJobCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, allow_inf_nan=False)
    input_path: str = Field(default="sample_test_cases.jsonl", min_length=1)
    provider: Provider = "mock"
    model_name: str = Field(default="mock-baseline", min_length=1)
    model_version: str = ""
    dataset_version: str | None = None
    evaluation_mode: Literal["regression", "exploratory", "adversarial", "trace_replay"] = "regression"
    oracle_profile: Literal["default"] = "default"
    temperature: Temperature = 0.0
    max_output_tokens: MaxOutputTokens = DEFAULT_MAX_TOKENS
    timeout_seconds: TimeoutSeconds = DEFAULT_TIMEOUT_SECONDS
    repeat_count: RepeatCount = 1
    limit: int | None = Field(default=None, ge=1)
    notes: str = ""
    target_id: str | None = None
    seed: Seed = 42
    top_p: TopP | None = None
    settings: Settings = Field(default_factory=dict)


_JOB_COLUMNS = """
    job_id, status, input_path, provider, model_name, dataset_version, evaluation_mode, oracle_profile,
    temperature, max_output_tokens, timeout_seconds, repeat_count, test_case_limit, notes, linked_run_id,
    failure_reason, created_at, started_at, completed_at, updated_at, dataset_sha256, dataset_snapshot,
    source_job_id, queued_at, model_version, target_id, seed, top_p, study_id, settings
"""


def create_evaluation_job(payload: EvaluationJobCreate, *, dataset_sha256="", dataset_snapshot=None, source_job_id=None,
                          study_id=None) -> EvaluationJob:
    initialize_schema()
    conn = get_connection()
    now = datetime.now(timezone.utc)
    job = EvaluationJob(
        dataset_sha256=dataset_sha256,
        dataset_snapshot=dataset_snapshot or [],
        source_job_id=source_job_id,
        study_id=study_id,
        job_id=str(uuid4()),
        status="draft",
        input_path=payload.input_path,
        provider=payload.provider,
        model_name=payload.model_name,
        model_version=payload.model_version or "n/a",
        dataset_version=payload.dataset_version,
        evaluation_mode=payload.evaluation_mode,
        oracle_profile=payload.oracle_profile.strip() or "default",
        temperature=float(payload.temperature),
        max_output_tokens=int(payload.max_output_tokens),
        timeout_seconds=float(payload.timeout_seconds),
        repeat_count=int(payload.repeat_count),
        limit=payload.limit,
        notes=payload.notes.strip(),
        target_id=payload.target_id,
        seed=payload.seed,
        top_p=payload.top_p,
        settings=payload.settings,
        created_at=now,
        updated_at=now,
    )
    conn.execute(
        f"""
        INSERT INTO evaluation_jobs ({_JOB_COLUMNS})
        VALUES ({", ".join("?" for _ in _JOB_COLUMNS.split(","))});
        """,
        [
            job.job_id,
            job.status,
            job.input_path,
            job.provider,
            job.model_name,
            job.dataset_version,
            job.evaluation_mode,
            job.oracle_profile,
            job.temperature,
            job.max_output_tokens,
            job.timeout_seconds,
            job.repeat_count,
            job.limit,
            job.notes,
            job.linked_run_id,
            job.failure_reason,
            job.created_at,
            job.started_at,
            job.completed_at,
            job.updated_at,
            job.dataset_sha256,
            json.dumps(job.dataset_snapshot),
            job.source_job_id,
            job.queued_at,
            job.model_version,
            job.target_id,
            job.seed,
            job.top_p,
            job.study_id,
            json.dumps(job.settings),
        ],
    )
    conn.close()
    return job


def get_evaluation_job(job_id: str) -> EvaluationJob | None:
    initialize_schema()
    conn = get_connection()
    row = conn.execute(
        f"""
        SELECT {_JOB_COLUMNS}
        FROM evaluation_jobs
        WHERE job_id = ?;
        """,
        [job_id],
    ).fetchone()
    conn.close()
    if row is None:
        return None
    return _row_to_job(row)


def list_evaluation_jobs(
    limit: int = 100,
    status: EvaluationJobStatus | None = None,
    offset: int = 0,
    sort_by: str = "created_at",
    sort_order: str = "desc",
    search_query: str | None = None,
) -> list[EvaluationJob]:
    """Jobs without their frozen cases, which can be megabytes per job; `get_evaluation_job` has them."""
    initialize_schema()
    conn = get_connection()
    effective_offset = max(0, int(offset))
    resolved_sort_by = sort_by if sort_by in {"created_at", "updated_at", "queued_at"} else "created_at"
    resolved_sort_order = "ASC" if sort_order.strip().lower() == "asc" else "DESC"
    normalized_search_query = (search_query or "").strip().lower()
    search_term = f"%{normalized_search_query}%"
    where_clauses: list[str] = []
    params: list[object] = []
    if status is not None:
        where_clauses.append("status = ?")
        params.append(status)
    if normalized_search_query:
        where_clauses.append(
            """
            (
                LOWER(job_id) LIKE ?
                OR LOWER(provider) LIKE ?
                OR LOWER(model_name) LIKE ?
                OR LOWER(COALESCE(dataset_version, '')) LIKE ?
                OR LOWER(COALESCE(notes, '')) LIKE ?
            )
            """
        )
        params.extend([search_term] * 5)
    where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
    rows = conn.execute(
        f"""
        SELECT {_JOB_COLUMNS.replace('dataset_snapshot', 'NULL')}
        FROM evaluation_jobs
        {where_sql}
        ORDER BY {resolved_sort_by} {resolved_sort_order}, job_id {resolved_sort_order}
        LIMIT ? OFFSET ?;
        """,
        [*params, limit, effective_offset],
    ).fetchall()
    conn.close()
    return [_row_to_job(row) for row in rows]


def list_study_jobs(study_id: str) -> list[EvaluationJob]:
    initialize_schema()
    conn = get_connection()
    rows = conn.execute(f"SELECT {_JOB_COLUMNS} FROM evaluation_jobs WHERE study_id = ? ORDER BY created_at, job_id;", [study_id]).fetchall()
    conn.close()
    return [_row_to_job(row) for row in rows]


def list_study_rows(limit: int) -> list[dict]:
    """Newest studies first: id, creation time, dataset and candidate labels."""
    initialize_schema()
    conn = get_connection()
    rows = conn.execute(
        """
        SELECT study_id, MIN(created_at), ANY_VALUE(input_path), ANY_VALUE(dataset_version),
               LIST(DISTINCT COALESCE(target_id, model_name) ORDER BY COALESCE(target_id, model_name)),
               COUNT(*) FILTER (status IN ('draft', 'queued', 'running'))
        FROM evaluation_jobs WHERE study_id IS NOT NULL
        GROUP BY study_id ORDER BY MIN(created_at) DESC LIMIT ?;
        """,
        [limit],
    ).fetchall()
    conn.close()
    return [dict(zip(("study_id", "created_at", "input_path", "dataset_version", "candidates", "open_jobs"), row)) for row in rows]


def first_run_facts() -> dict:
    """What the first-run guide derives its steps from."""
    initialize_schema()
    conn = get_connection()
    row = conn.execute(
        """
        SELECT ARG_MAX(job_id, completed_at) FILTER (status = 'completed'),
               COUNT(*) FILTER (status = 'completed' AND provider <> 'mock') > 0,
               COUNT(study_id) > 0
        FROM evaluation_jobs;
        """
    ).fetchone()
    conn.close()
    return {"latest_completed_job_id": row[0], "real_run": bool(row[1]), "study": bool(row[2])}


def count_evaluation_jobs(status: EvaluationJobStatus | None = None, search_query: str | None = None) -> int:
    initialize_schema()
    conn = get_connection()
    normalized_search_query = (search_query or "").strip().lower()
    search_term = f"%{normalized_search_query}%"
    where_clauses: list[str] = []
    params: list[object] = []
    if status is not None:
        where_clauses.append("status = ?")
        params.append(status)
    if normalized_search_query:
        where_clauses.append(
            """
            (
                LOWER(job_id) LIKE ?
                OR LOWER(provider) LIKE ?
                OR LOWER(model_name) LIKE ?
                OR LOWER(COALESCE(dataset_version, '')) LIKE ?
                OR LOWER(COALESCE(notes, '')) LIKE ?
            )
            """
        )
        params.extend([search_term] * 5)
    where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
    row = conn.execute(
        f"SELECT COUNT(*) FROM evaluation_jobs {where_sql};",
        params,
    ).fetchone()
    conn.close()
    return int((row or [0])[0] or 0)


_UNSET = object()


def update_evaluation_job(job_id: str, *, status=None, linked_run_id=_UNSET, failure_reason=_UNSET,
                          started_at=_UNSET, completed_at=_UNSET, queued_at=_UNSET,
                          expected_statuses: tuple[str, ...] | None = None) -> EvaluationJob | None:
    initialize_schema()
    updates = {"updated_at": datetime.now(timezone.utc)}
    if status is not None:
        updates["status"] = status
    for field, value in {"linked_run_id": linked_run_id, "failure_reason": failure_reason,
                         "started_at": started_at, "completed_at": completed_at, "queued_at": queued_at}.items():
        if value is not _UNSET:
            updates[field] = value
    where = "job_id=?"
    params = [*updates.values(), job_id]
    if expected_statuses:
        where += f" AND status IN ({', '.join('?' for _ in expected_statuses)})"
        params.extend(expected_statuses)
    conn = get_connection()
    try:
        row = conn.execute(f"UPDATE evaluation_jobs SET {', '.join(field + '=?' for field in updates)} "
                           f"WHERE {where} RETURNING job_id", params).fetchone()
        if row is None and expected_statuses:
            raise ValueError("Job state changed; reload before retrying this action.")
    finally:
        conn.close()
    return get_evaluation_job(job_id) if row else None


def evaluation_job_status_counts() -> dict[str, int]:
    initialize_schema()
    conn = get_connection()
    rows = conn.execute(
        """
        SELECT status, COUNT(*) AS status_count
        FROM evaluation_jobs
        GROUP BY status
        ORDER BY status;
        """
    ).fetchall()
    conn.close()
    counts = {
        "draft": 0,
        "queued": 0,
        "running": 0,
        "completed": 0,
        "failed": 0,
        "canceled": 0,
    }
    for status, status_count in rows:
        normalized = str(status or "").strip().lower()
        if normalized in counts:
            counts[normalized] = int(status_count or 0)
    return counts


def _row_to_job(row: tuple) -> EvaluationJob:
    return EvaluationJob(
        job_id=row[0],
        status=row[1],
        input_path=row[2],
        provider=row[3],
        model_name=row[4],
        dataset_version=row[5],
        evaluation_mode=row[6],
        oracle_profile=row[7],
        temperature=float(row[8] or 0.0),
        max_output_tokens=int(row[9] or 128),
        timeout_seconds=float(row[10] or 30.0),
        repeat_count=int(row[11] or 1),
        limit=int(row[12]) if row[12] is not None else None,
        notes=row[13] or "",
        linked_run_id=row[14],
        failure_reason=row[15],
        created_at=row[16],
        started_at=row[17],
        completed_at=row[18],
        updated_at=row[19],
        dataset_sha256=row[20] or "",
        dataset_snapshot=json.loads(row[21] or "[]"),
        source_job_id=row[22],
        queued_at=row[23],
        model_version=row[24] or "n/a",
        target_id=row[25],
        seed=int(row[26]) if row[26] is not None else 42,  # 42 was hard-coded before seed became a column
        top_p=float(row[27]) if row[27] is not None else None,
        study_id=row[28],
        settings=json.loads(row[29] or "{}"),
    )
