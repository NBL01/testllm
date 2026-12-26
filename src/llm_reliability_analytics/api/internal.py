"""Backend-owned run comparison for the client: eligibility and side-by-side evidence."""

from __future__ import annotations

from typing import Any

import duckdb
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, field_validator

from llm_reliability_analytics.analytics.comparison import changed_cases, compare_runs, eligibility, run_differences
from llm_reliability_analytics.analytics.reliability import ReliabilityReport, compute_reliability_report
from llm_reliability_analytics.models.domain import TestResult
from llm_reliability_analytics.storage.db import get_db_path
from llm_reliability_analytics.workflow.evaluation_jobs import EvaluationJobNotFoundError, compare_run_sources, get_run_evidence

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
        # Ponytail: selected runs are materialized in memory; use paged aggregation for large histories.
        evidence = {run_id: get_run_evidence(run_id) for run_id in run_ids}
    except EvaluationJobNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except duckdb.Error as exc:
        raise HTTPException(status_code=503, detail="Backend database could not be read.") from exc
    return ({run_id: run for run_id, (run, _) in evidence.items()},
            {run_id: rows for run_id, (_, rows) in evidence.items()})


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
    answers = [[(row.test_case_id, row.actual_answer) for row in results[run_id]] for run_id in request.run_ids]
    comparison = compare_runs(results[request.run_ids[0]], results[request.run_ids[1]], request.min_effect)
    return {"eligibility": verdict, "baseline_report": reports[0], "candidate_report": reports[1],
            "differences": run_differences(runs[request.run_ids[0]], runs[request.run_ids[1]]),
            "answers_changed": changed_cases(*answers), "sources_changed": compare_run_sources(*request.run_ids), **comparison}
