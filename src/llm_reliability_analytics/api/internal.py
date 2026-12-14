"""Backend-owned run comparison for the client: eligibility and side-by-side evidence."""

from __future__ import annotations

from typing import Any

import duckdb
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, field_validator

from llm_reliability_analytics.analytics.comparison import compare_runs, eligibility
from llm_reliability_analytics.analytics.reliability import ReliabilityReport, compute_reliability_report
from llm_reliability_analytics.models.domain import TestResult
from llm_reliability_analytics.storage.db import get_connection, get_db_path
from llm_reliability_analytics.storage.duckdb_store import fetch_results_for_run

router = APIRouter(prefix="/internal", tags=["internal"])


class MetricsRequest(BaseModel):
    run_ids: list[str] = Field(min_length=2, max_length=2, description="Baseline, then candidate.")
    min_effect: float = Field(default=0.10, gt=0, lt=1, description="Smallest pass-rate difference worth detecting.")

    @field_validator("run_ids")
    @classmethod
    def valid_run_ids(cls, values: list[str]) -> list[str]:
        values = [value.strip() for value in values]
        if any(not value for value in values) or len(set(values)) != len(values):
            raise ValueError("Run IDs must be nonempty and distinct.")
        return values


def _metric_context(run_ids: list[str]) -> tuple[dict[str, dict], dict[str, list[TestResult]]]:
    if not get_db_path().is_file():
        raise HTTPException(status_code=503, detail="Backend database is unavailable.")
    try:
        conn = get_connection()
        try:
            placeholders = ", ".join("?" for _ in run_ids)
            cursor = conn.execute(f"SELECT * FROM test_runs WHERE id IN ({placeholders})", run_ids)
            columns = [column[0] for column in cursor.description]
            runs = {row["id"]: row for row in (dict(zip(columns, values)) for values in cursor.fetchall())}
        finally:
            conn.close()
        missing = [run_id for run_id in run_ids if run_id not in runs]
        if missing:
            raise HTTPException(status_code=404, detail=f"Run not found: {', '.join(missing)}")
        # Ponytail: selected runs are materialized in memory; use paged aggregation for large histories.
        results = {run_id: fetch_results_for_run(run_id) for run_id in run_ids}
    except duckdb.Error as exc:
        raise HTTPException(status_code=503, detail="Backend database could not be read.") from exc
    return runs, results


def _report_for(run_id: str, runs: dict[str, dict], results: dict[str, list[TestResult]]) -> ReliabilityReport:
    return compute_reliability_report(
        results[run_id], run_id=run_id, dataset_version=runs[run_id]["dataset_version"],
    )


@router.post("/metrics/compare")
def metrics_compare(request: MetricsRequest) -> dict[str, Any]:
    runs, results = _metric_context(request.run_ids)
    verdict = eligibility(runs, results)
    if not verdict["eligible"]:
        raise HTTPException(status_code=409, detail=verdict)
    reports = [_report_for(run_id, runs, results) for run_id in request.run_ids]
    comparison = compare_runs(results[request.run_ids[0]], results[request.run_ids[1]], request.min_effect)
    return {"eligibility": verdict, "baseline_report": reports[0], "candidate_report": reports[1], **comparison}
