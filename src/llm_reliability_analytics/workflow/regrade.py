"""Grade the saved answers of a finished job again, with edited rules, without calling the model."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, Field

from llm_reliability_analytics.models.domain import OracleType, TestCase, TestResult
from llm_reliability_analytics.storage.duckdb_store import (
    attach_target_results,
    fetch_results_for_run,
    fetch_run_metadata,
    insert_batch_results,
)
from llm_reliability_analytics.storage.evaluation_job_repository import (
    EvaluationJob,
    EvaluationJobCreate,
    create_evaluation_job,
    update_evaluation_job,
)
from llm_reliability_analytics.storage.trace_repository import capture_traces_for_run
from llm_reliability_analytics.workflow.evaluation_jobs import (
    EvaluationJobConflictError,
    create_job_run,
    get_job,
    snapshot_sha256,
)
from llm_reliability_analytics.workflow.service import reset_grading, score_results_with_oracles


class RuleEdit(BaseModel):
    test_case_id: str
    oracle_type: OracleType
    expected_answer: str
    metadata: dict[str, Any] = Field(default_factory=dict)


class RegradeRequest(BaseModel):
    edits: list[RuleEdit] = Field(default_factory=list)
    rules_from_job_id: str | None = Field(default=None, description="Start from the rules of another job with the same questions.")
    save: bool = Field(default=False, description="Store the outcome as a new completed job; false only previews it.")


class RegradedAttempt(BaseModel):
    test_case_id: str
    attempt_index: int
    actual_answer: str | None
    was_correct: bool
    is_correct: bool
    error_type: str | None
    explanation: str | None


class RegradeResult(BaseModel):
    attempts: int
    passed_before: int
    passed_after: int
    items: list[RegradedAttempt] = Field(description="Every attempt of an edited case, and any other attempt whose verdict changed.")
    job: EvaluationJob | None = None


def regrade_job(job_id: str, request: RegradeRequest) -> RegradeResult:
    source = get_job(job_id)
    if source.status != "completed" or not source.linked_run_id:
        raise EvaluationJobConflictError("Only a completed job can be graded again.")
    snapshot = _edited_snapshot(source, request)
    results = fetch_results_for_run(source.linked_run_id)
    if not results:
        raise EvaluationJobConflictError("This job has no saved answers.")
    attach_target_results(results)
    before = [result.is_correct for result in results]
    reset_grading(results)
    score_results_with_oracles([TestCase.model_validate(case) for case in snapshot], results)

    edited = {edit.test_case_id for edit in request.edits}
    outcome = RegradeResult(
        attempts=len(results), passed_before=sum(before), passed_after=sum(result.is_correct for result in results),
        items=[RegradedAttempt(was_correct=was, **result.model_dump(include=set(RegradedAttempt.model_fields) - {"was_correct"}))
               for was, result in zip(before, results) if result.test_case_id in edited or was != result.is_correct])
    if request.save:
        broken = next((result for result in results if result.test_case_id in edited
                       and (result.error_type or "").startswith(("invalid_", "oracle_"))), None)
        if broken is not None:
            raise ValueError(f"The rule of case {broken.test_case_id} cannot be used: {broken.explanation}")
        outcome.job = _store(source, snapshot, results)
    return outcome


def _edited_snapshot(source: EvaluationJob, request: RegradeRequest) -> list[dict]:
    rules = get_job(request.rules_from_job_id) if request.rules_from_job_id else source
    snapshot = rules.dataset_snapshot
    if not snapshot or not source.dataset_snapshot:
        raise ValueError("A job created before dataset snapshots existed cannot be graded again: its rules are not known.")
    if {case["id"]: case["prompt"] for case in snapshot} != {case["id"]: case["prompt"] for case in source.dataset_snapshot}:
        raise ValueError("The two jobs ask different questions, so the rules of one cannot grade the other.")
    edits = {edit.test_case_id: edit.model_dump(mode="json", exclude={"test_case_id"}) for edit in request.edits}
    if unknown := edits.keys() - {case["id"] for case in snapshot}:
        raise ValueError(f"Unknown test case: {', '.join(sorted(unknown))}")
    return [{**case, **edits.get(case["id"], {})} for case in snapshot]


def _store(source: EvaluationJob, snapshot: list[dict], results: list[TestResult]) -> EvaluationJob:
    payload = EvaluationJobCreate.model_validate(
        {**source.model_dump(include=set(EvaluationJobCreate.model_fields)), "dataset_version": snapshot[0]["dataset_version"]})
    now = datetime.now(timezone.utc)
    job = create_evaluation_job(payload, dataset_sha256=snapshot_sha256(snapshot), dataset_snapshot=snapshot)
    fingerprint = fetch_run_metadata(source.linked_run_id).get("fingerprint")
    run = create_job_run(job, metadata={"regraded_from": source.job_id, **({"fingerprint": fingerprint} if fingerprint else {})})
    for result in results:
        result.run_id = run.id
    insert_batch_results(results)
    capture_traces_for_run(results)
    return update_evaluation_job(job.job_id, status="completed", linked_run_id=run.id, started_at=now,
                                 completed_at=datetime.now(timezone.utc)) or job
