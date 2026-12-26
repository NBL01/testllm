"""Workflow helpers for product-level evaluation jobs."""

from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
import logging
import re
import threading
import time
from collections.abc import Callable
from pathlib import Path
from uuid import uuid4
from typing import Any, Literal, cast

import duckdb
from pydantic import BaseModel

from llm_reliability_analytics.analytics.comparison import changed_cases
from llm_reliability_analytics.analytics.reliability import ReliabilityReport
from llm_reliability_analytics.ingestion.config_loader import loaded_config
from llm_reliability_analytics.i18n import DEFAULT_LOCALE
from llm_reliability_analytics.ingestion.loader import DATA_DIRS, IngestionSummary, load_test_cases, resolve_input_path
from llm_reliability_analytics.models.config import Provider, RunConfig, Settings, TargetConfig, accepted_settings, resolve_settings
from llm_reliability_analytics.models.domain import TestCase, TestResult, TestRun
from llm_reliability_analytics.runner.client_factory import build_llm_client
from llm_reliability_analytics.runner.fingerprint import add_response_model, probe_fingerprint
from llm_reliability_analytics.runner.http_target import build_http_client
from llm_reliability_analytics.runner.python_target import build_python_client
from llm_reliability_analytics.runner.recorder import RecorderAddressError, recorder_app, recorder_server, telemetry_app  # noqa: F401 - served by main and the CLI
from llm_reliability_analytics.runner.openai_compatible_client import resolve_endpoint
from llm_reliability_analytics.runner.test_runner import cut_raw
from llm_reliability_analytics.storage.db import get_connection
from llm_reliability_analytics.reporting.markdown import append_job_context, render_markdown_report
from llm_reliability_analytics.reporting.csv_export import export_failed_cases_csv
from llm_reliability_analytics.storage.duckdb_store import create_test_run, fetch_results_for_run, fetch_run_row, fetch_sources
from llm_reliability_analytics.storage.evaluation_job_repository import (
    EvaluationJob,
    EvaluationJobCreate,
    EvaluationJobStatus,
    count_evaluation_jobs,
    create_evaluation_job,
    evaluation_job_status_counts,
    get_evaluation_job,
    list_evaluation_jobs,
    update_evaluation_job,
)
from llm_reliability_analytics.storage.test_set_repository import SET_PREFIX, get_test_set, parse_set_path
from llm_reliability_analytics.storage.trace_repository import fetch_traces_page
from llm_reliability_analytics.workflow.service import (
    RunBatchWorkflowResult,
    RunReportResult,
    run_batch_workflow,
    run_report_workflow,
)


class EvaluationJobRunResult(BaseModel):
    job: EvaluationJob
    result: RunBatchWorkflowResult


class EvaluationJobQueueProcessResult(BaseModel):
    requested_max_jobs: int
    processed_count: int
    results: list[EvaluationJobRunResult]
    failures: list[dict[str, str]] = []


class EvaluationJobQueueScheduleResult(BaseModel):
    requested_max_jobs: int
    scheduled_count: int
    job_ids: list[str]


logger = logging.getLogger(__name__)
# One worker serializes executions for DuckDB's single writer. Waiting jobs stay `queued`
# in the database, so a restart loses only the in-flight run (recovered as failed).
# Ponytail: in-process, one process only; move to a durable external worker if runs must
# survive restarts mid-execution or execute in parallel.
_worker: ThreadPoolExecutor | None = None

# Progress and stop requests for runs executing in this process (the single DB-owning API).
_progress_lock = threading.Lock()
_progress: dict[str, tuple[int, int]] = {}
_stop_requests: dict[str, str] = {}


def job_progress(job_id: str) -> tuple[int, int, bool] | None:
    """(attempts done, total attempts, stop requested) while this process executes the job."""
    with _progress_lock:
        if job_id not in _progress:
            return None
        done, total = _progress[job_id]
        return done, total, job_id in _stop_requests


def _track_progress(job_id: str) -> Callable[[int, int], bool]:
    def on_attempt(done: int, total: int) -> bool:
        with _progress_lock:
            _progress[job_id] = (done, total)
            return job_id not in _stop_requests
    return on_attempt


def _submit(task: Callable[[str], Any], job_id: str) -> Future:
    global _worker
    with _progress_lock:
        if _worker is None:
            _worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="evaluation-worker")
        return _worker.submit(task, job_id)


def stop_worker(reason: str = "API shutting down.", wait: bool = True) -> None:
    """Shutdown hook: drop jobs not started yet (they stay queued in the database) and stop the
    running one after its current attempt, keeping its partial evidence. Without this, interpreter
    exit would run every scheduled job to completion before the process could stop."""
    global _worker
    with _progress_lock:
        for job_id in _progress:
            _stop_requests.setdefault(job_id, reason)
        worker, _worker = _worker, None
    if worker is not None:
        worker.shutdown(wait=wait, cancel_futures=True)


def _release_progress(job_id: str) -> tuple[int, int, str | None]:
    with _progress_lock:
        done, total = _progress.pop(job_id, (0, 0))
        return done, total, _stop_requests.pop(job_id, None)


class EvaluationJobQueueStatsResult(BaseModel):
    total: int
    by_status: dict[str, int]


class EvaluationJobCancelRequest(BaseModel):
    reason: str = ""


class EvaluationJobRetryRequest(BaseModel):
    queue: bool = False


class EvaluationJobListResult(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[EvaluationJob]


class EvaluationJobSummaryResult(BaseModel):
    job: EvaluationJob
    report: ReliabilityReport


class EvaluationJobFailedCase(BaseModel):
    test_case_id: str
    attempt_index: int
    category: str | None = None
    test_source: str | None = None
    oracle_type: str | None = None
    expected_answer: str | None = None
    actual_answer: str | None = None
    is_correct: bool
    score: float
    error_type: str | None = None
    explanation: str | None = None
    latency_ms: float


class EvaluationJobReportPayload(BaseModel):
    job: EvaluationJob
    run_id: str
    markdown_report: str
    report: ReliabilityReport


class EvaluationJobClientReportPayload(BaseModel):
    job: EvaluationJob
    run_id: str
    generated_at: datetime
    report: ReliabilityReport
    failed_case_total: int
    failed_cases_sample: list[EvaluationJobFailedCase]
    markdown_report: str


class EvaluationJobFailedCasesResult(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[EvaluationJobFailedCase]


class EvaluationJobTracesResult(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[dict[str, Any]]


class EvaluationJobNotFoundError(ValueError):
    """Raised when a requested job does not exist."""


class EvaluationJobConflictError(ValueError):
    """Raised when the job's current state rejects a lifecycle action."""


class EmptyDatasetError(ValueError):
    """Raised when a dataset file holds no valid cases and no invalid rows."""


def _resolve_target(target_id: str | None) -> tuple[RunConfig | None, TargetConfig | None]:
    """The one mode rule: built-in mode takes no target; with a config loaded every job names one."""
    config = loaded_config()
    if config is None:
        if target_id is not None:
            raise ValueError("target_id needs a config file; set LLM_RELIABILITY_CONFIG or start with `llmrel serve --config`.")
        return None, None
    ids = ", ".join(item.id for item in config.targets)
    if target_id is None:
        raise ValueError(f"target_id is required when a config is loaded; available: {ids}")
    for target in config.targets:
        if target.id == target_id:
            return config, target
    raise ValueError(f"Unknown target '{target_id}'; available: {ids}")


def _apply_target(payload: EvaluationJobCreate) -> EvaluationJobCreate:
    config, target = _resolve_target(payload.target_id)
    if config is None or target is None:
        if payload.provider in {"http", "python"}:
            raise ValueError(f"provider {payload.provider} is only available through a configured target; pass target_id.")
        return payload.model_copy(update={"settings": resolve_settings(accepted_settings(payload.provider), payload.settings)})
    if target.provider == "openai_compatible":
        resolve_endpoint(target)  # fails early on a missing key; the resolved key is discarded
    elif target.provider == "http":
        build_http_client(target)  # fails early on a missing secret or unreadable TLS file; the client is discarded
    elif target.provider == "python":
        build_python_client(target)  # fails early on a wrong module or function name
    defaults = {name: value for name, value in config.defaults.job_fields().items() if name not in payload.model_fields_set}
    return payload.model_copy(update={**defaults, "provider": target.provider, "model_name": target.model,
                                      "model_version": payload.model_version or target.model_version,
                                      "settings": resolve_settings(target.accepted_settings(), payload.settings)})


class TargetCheckResult(BaseModel):
    ok: bool
    error_type: str | None = None
    error: str | None = None
    latency_ms: float
    output: str | None = None
    contexts: list[Any] | None = None
    tool_calls: list[Any] | None = None
    raw: str | None = None
    metadata: dict[str, Any] = {}
    fingerprint: dict[str, Any] | None = None


def _redact(value: Any, secret: str) -> Any:
    if not secret:
        return value
    if isinstance(value, str):
        return value.replace(secret, "[redacted]")
    if isinstance(value, dict):
        return {_redact(key, secret): _redact(item, secret) for key, item in value.items()}
    if isinstance(value, list):
        return [_redact(item, secret) for item in value]
    return value


def check_target(target_id: str, prompt: str, settings: Settings | None = None) -> TargetCheckResult:
    """One prompt through a configured target with the config defaults and these settings; nothing is stored."""
    config, target = _resolve_target(target_id)
    assert config is not None and target is not None  # an id either resolves or raises
    defaults = config.defaults
    client = build_llm_client(
        provider=target.provider, run_mode=_execution_target(target.provider)[1], model_name=target.model,
        temperature=defaults.temperature, max_output_tokens=defaults.max_tokens, timeout_seconds=defaults.timeout,
        seed=defaults.seed, top_p=defaults.top_p, target=target,
        settings=resolve_settings(target.accepted_settings(), settings or {}))
    error: Exception | None = None
    start = time.perf_counter()
    try:
        generation = client.generate_with_metadata(prompt, seed=defaults.seed)
    except Exception as exc:  # noqa: BLE001 - the failure is the result of the check
        error, generation = exc, getattr(exc, "generation", None)
    latency_ms = (time.perf_counter() - start) * 1000 - (generation.overhead_ms if generation is not None else 0)
    fingerprint = probe_fingerprint(client, target)
    if fingerprint is not None:
        add_response_model(fingerprint, client)
    result = TargetCheckResult(
        ok=error is None, latency_ms=latency_ms, fingerprint=fingerprint,
        raw=cut_raw(generation.raw if generation is not None and generation.raw is not None else client.last_response))
    if generation is not None:
        result.metadata = generation.metadata
    if error is not None:
        result.error_type, result.error = type(error).__name__, str(error)
    elif generation is not None:
        result.output, result.contexts, result.tool_calls = generation.text, generation.contexts, generation.tool_calls
    secret = getattr(client, "api_key", "")  # raw and errors are already redacted; the parsed fields are not
    for name in ("output", "metadata"):
        setattr(result, name, _redact(getattr(result, name), secret))
    return result


SHOWN_PROBLEMS = 10


def usable_cases(cases: list[TestCase], summary: IngestionSummary) -> list[TestCase]:
    """The cases when every row is valid and has its own id; otherwise an error that names the rows."""
    if not cases and not summary.invalid_rows:
        raise EmptyDatasetError("Dataset contains no test cases.")
    if not cases or summary.invalid_rows:
        shown = "\n".join(summary.problems[:SHOWN_PROBLEMS])
        more = f"\n... and {summary.invalid_rows - SHOWN_PROBLEMS} more" if summary.invalid_rows > SHOWN_PROBLEMS else ""
        raise ValueError(f"Dataset must contain valid cases only ({summary.invalid_rows} invalid rows).\n{shown}{more}")
    if len({case.id for case in cases}) != len(cases):
        raise ValueError("Dataset contains duplicate test case IDs.")
    return cases


def load_cases(input_path: str) -> list[TestCase]:
    """The cases behind an input_path: a version of a test set kept in the app, or a file the server can read."""
    if not input_path.startswith(SET_PREFIX):
        return usable_cases(*load_test_cases(input_path))
    reference = parse_set_path(input_path)
    saved = get_test_set(*reference) if reference else None
    if saved is None:
        raise ValueError(f"Test set not found: {input_path}")
    return [TestCase.model_validate(case) for case in saved.cases]


def create_job(payload: EvaluationJobCreate, study_id: str | None = None) -> EvaluationJob:
    payload = _apply_target(payload)
    _validate_job_create_payload(payload)
    cases = load_cases(payload.input_path)
    cases = [case for case in cases if case.status in (None, "approved")]
    if not cases:
        raise EmptyDatasetError("Dataset contains no approved test cases.")
    if payload.limit is not None:
        cases = cases[:payload.limit]
    if payload.dataset_version:
        for case in cases:
            case.dataset_version = payload.dataset_version
    elif len({case.dataset_version for case in cases}) != 1:
        raise ValueError("Dataset has mixed versions; provide an explicit dataset_version.")
    payload = payload.model_copy(update={"dataset_version": cases[0].dataset_version})
    snapshot = [case.model_dump(mode="json", exclude_none=True) for case in cases]
    return create_evaluation_job(payload, dataset_sha256=snapshot_sha256(snapshot), dataset_snapshot=snapshot, study_id=study_id)


def snapshot_sha256(snapshot: list[dict]) -> str:
    return hashlib.sha256(json.dumps(snapshot, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def create_job_run(job: EvaluationJob, *, metadata: dict[str, Any] | None = None, run_id: str | None = None, connection=None) -> TestRun:
    """The run row of a job, with everything the comparison rules read later."""
    provider, mode = _execution_target(job.provider)
    return create_test_run(
        name=f"evaluation-job-{job.job_id[:8]}", model_name=job.model_name, model_version=job.model_version, provider=provider,
        dataset_version=job.dataset_version or "v1", evaluation_mode=job.evaluation_mode,
        temperature=job.temperature, max_output_tokens=job.max_output_tokens, repeat_count=job.repeat_count, mode=mode,
        notes=job.notes,
        metadata={"job_id": job.job_id, "dataset_sha256": job.dataset_sha256,
                  "configuration": job.model_dump(mode="json", exclude={"dataset_snapshot"}), **(metadata or {})},
        run_id=run_id, connection=connection)


def duplicate_job(job_id: str, provider: str | None = None, model_name: str | None = None,
                  model_version: str | None = None, target_id: str | None = None, study_id: str | None = None,
                  settings: Settings | None = None) -> EvaluationJob:
    """Copy a job's frozen snapshot and settings into a new draft; optionally swap only the model
    (or, with a config loaded, the target) or some settings, which keeps the pair comparable by construction."""
    source = get_job(job_id)
    model_name = (model_name or "").strip()
    if target_id is not None and (provider or model_name):
        raise ValueError("provider and model_name cannot be combined with target_id.")
    new_provider = provider or source.provider
    if new_provider != source.provider and not model_name:
        raise ValueError("model_name is required when changing the provider.")
    keep_target = not (provider or model_name)
    kept = {} if target_id is not None else source.settings if keep_target else {
        name: value for name, value in source.settings.items() if name in accepted_settings(new_provider)}
    payload = EvaluationJobCreate(
        input_path=source.input_path,
        provider=cast(Provider, new_provider),
        model_name=model_name or source.model_name,
        model_version=(model_version or "").strip() or ("" if target_id is not None else source.model_version),
        target_id=target_id if target_id is not None else (source.target_id if keep_target else None),
        seed=source.seed,
        top_p=source.top_p,
        settings={**kept, **(settings or {})},
        dataset_version=source.dataset_version,
        evaluation_mode=cast(
            Literal["regression", "exploratory", "adversarial", "trace_replay"],
            source.evaluation_mode,
        ),
        oracle_profile=source.oracle_profile,
        temperature=source.temperature,
        max_output_tokens=source.max_output_tokens,
        timeout_seconds=source.timeout_seconds,
        repeat_count=source.repeat_count,
        limit=source.limit,
        notes=source.notes,
    )
    payload = _apply_target(payload)
    if (payload.provider, payload.model_name) != (source.provider, source.model_name):
        if target_id is None and payload.target_id is not None:
            raise ValueError(f"Target '{payload.target_id}' is now {payload.provider}/{payload.model_name}, but the job was created "
                             f"for {source.provider}/{source.model_name}; pass target_id to move the copy onto it.")
        _validate_model_choice(payload.provider, payload.model_name)
    _validate_model_version(payload.model_version)
    if not source.dataset_snapshot:
        return create_job(payload, study_id)
    duplicated = create_evaluation_job(payload, dataset_sha256=source.dataset_sha256,
                                      dataset_snapshot=source.dataset_snapshot, source_job_id=source.job_id,
                                      study_id=study_id)
    return duplicated


def retry_job(job_id: str, queue: bool = False) -> EvaluationJob:
    source = get_job(job_id)
    # A failed candidate may rejoin its study; a completed one may not, or a study could be re-rolled until it wins.
    duplicated = duplicate_job(job_id, study_id=source.study_id if source.status in {"failed", "canceled"} else None)
    if queue:
        queued = queue_job(duplicated.job_id)
        if queued is None:
            raise EvaluationJobNotFoundError(f"Evaluation job not found after retry queue update: {duplicated.job_id}")
        return queued
    return duplicated


def list_jobs(
    limit: int = 100,
    status: EvaluationJobStatus | None = None,
    offset: int = 0,
    sort_by: str = "created_at",
    sort_order: str = "desc",
    search_query: str | None = None,
) -> EvaluationJobListResult:
    normalized_status = status.strip() if isinstance(status, str) else None
    if normalized_status not in {"draft", "queued", "running", "completed", "failed", "canceled"}:
        normalized_status = None
    normalized_sort_by = sort_by.strip().lower()
    if normalized_sort_by not in {"created_at", "updated_at"}:
        normalized_sort_by = "created_at"
    normalized_sort_order = sort_order.strip().lower()
    if normalized_sort_order not in {"asc", "desc"}:
        normalized_sort_order = "desc"
    effective_offset = max(0, int(offset))
    normalized = cast(EvaluationJobStatus | None, normalized_status)
    items = list_evaluation_jobs(
        limit=limit,
        status=normalized,
        offset=effective_offset,
        sort_by=normalized_sort_by,
        sort_order=normalized_sort_order,
        search_query=search_query,
    )
    total = count_evaluation_jobs(status=normalized, search_query=search_query)
    return EvaluationJobListResult(
        total=total,
        limit=limit,
        offset=effective_offset,
        items=items,
    )


def get_job(job_id: str) -> EvaluationJob:
    job = get_evaluation_job(job_id)
    if job is None:
        raise EvaluationJobNotFoundError(f"Evaluation job not found: {job_id}")
    return job


def run_job(job_id: str) -> EvaluationJobRunResult:
    job = get_evaluation_job(job_id)
    if job is None:
        raise EvaluationJobNotFoundError(f"Evaluation job not found: {job_id}")

    if job.status not in {"draft", "queued"} or job.linked_run_id:
        raise EvaluationJobConflictError(f"Evaluation job cannot run from status={job.status}: {job_id}")
    if not job.dataset_snapshot:
        raise ValueError("This job was created before dataset snapshots existed. Duplicate it to freeze current inputs.")
    run_id = str(uuid4())
    started_at = datetime.now(timezone.utc)
    conn = get_connection()
    try:
        conn.execute("BEGIN TRANSACTION")
        claimed = conn.execute(
            "UPDATE evaluation_jobs SET status='running', linked_run_id=?, started_at=?, "
            "updated_at=?, failure_reason=NULL, completed_at=NULL "
            "WHERE job_id=? AND status IN ('draft','queued') AND linked_run_id IS NULL RETURNING job_id",
            [run_id, started_at, started_at, job_id]).fetchone()
        if not claimed:
            raise EvaluationJobConflictError("Job was already claimed or canceled. Reload its status.")
        execution_run = create_job_run(job, run_id=run_id, connection=conn)
        conn.execute("COMMIT")
    except duckdb.TransactionException as exc:
        _rollback_quietly(conn)
        if "conflict" in str(exc).lower():
            raise EvaluationJobConflictError("Job state changed; reload before retrying this action.") from exc
        raise
    except Exception:
        _rollback_quietly(conn)
        raise
    finally:
        conn.close()
    refreshed = get_job(job_id)

    evaluation_mode = cast(
        Literal["regression", "exploratory", "adversarial", "trace_replay"],
        refreshed.evaluation_mode,
    )
    with _progress_lock:
        _progress[job_id] = (0, len(refreshed.dataset_snapshot) * refreshed.repeat_count)
    try:
        _, target = _resolve_target(refreshed.target_id)
        if target is not None and (target.provider, target.model) != (refreshed.provider, refreshed.model_name):
            raise ValueError(f"Target '{target.id}' is now {target.provider}/{target.model}, but the job was created for "
                             f"{refreshed.provider}/{refreshed.model_name}; create a new job.")
        result = run_batch_workflow(
            input_path=refreshed.input_path,
            prepared_cases=[TestCase.model_validate(case) for case in refreshed.dataset_snapshot],
            execution_run=execution_run,
            run_name=execution_run.name,
            model_name=refreshed.model_name,
            provider=refreshed.provider,
            dataset_version=refreshed.dataset_version,
            evaluation_mode=evaluation_mode,
            temperature=refreshed.temperature,
            max_output_tokens=refreshed.max_output_tokens,
            timeout_seconds=refreshed.timeout_seconds,
            run_mode=_execution_target(refreshed.provider)[1],
            notes=refreshed.notes,
            limit=refreshed.limit,
            repeats_per_case=refreshed.repeat_count,
            seed=refreshed.seed,
            top_p=refreshed.top_p,
            target=target,
            settings=refreshed.settings,
            on_attempt=_track_progress(job_id),
        )
    except Exception as exc:  # noqa: BLE001 - persist failure before bubbling error
        _release_progress(job_id)
        _finish_run(run_id, "failed")
        failed = update_evaluation_job(
            job_id,
            status="failed",
            failure_reason=str(exc)[:1000],
            completed_at=datetime.now(timezone.utc),
        )
        if failed is None:
            raise EvaluationJobNotFoundError(f"Evaluation job not found after failure update: {job_id}") from exc
        raise

    done, total, stop_reason = _release_progress(job_id)
    if stop_reason is not None and done < total:
        # Stopped early: the attempts that ran were scored and stored like any other evidence.
        _finish_run(run_id, "canceled")
        stopped = update_evaluation_job(
            job_id, status="canceled", linked_run_id=result.run_id, completed_at=datetime.now(timezone.utc),
            failure_reason=f"{stop_reason} Stopped after {done} of {total} attempts; partial evidence was kept."[:1000],
        )
        if stopped is None:
            raise EvaluationJobNotFoundError(f"Evaluation job not found after stop update: {job_id}")
        return EvaluationJobRunResult(job=stopped, result=result)

    _finish_run(run_id, "completed")
    completed = update_evaluation_job(
        job_id,
        status="completed",
        linked_run_id=result.run_id,
        failure_reason=None,
        completed_at=datetime.now(timezone.utc),
    )
    if completed is None:
        raise EvaluationJobNotFoundError(f"Evaluation job not found after completion update: {job_id}")

    return EvaluationJobRunResult(job=completed, result=result)


def get_run_evidence(run_id: str) -> tuple[dict[str, Any], list[TestResult]]:
    """The stored test_runs row and attempt results of a run, as the comparison rules read them."""
    run = fetch_run_row(run_id)
    if run is None:
        raise EvaluationJobNotFoundError(f"Run not found: {run_id}")
    return run, fetch_results_for_run(run_id)


def compare_run_sources(baseline_run_id: str, candidate_run_id: str) -> dict[str, int] | None:
    return changed_cases(fetch_sources(baseline_run_id), fetch_sources(candidate_run_id))


def _execution_target(provider: str) -> tuple[str, Literal["mock", "real_local", "real_api"]]:
    """Stored run provider and execution mode for a job provider."""
    if provider in {"ollama", "local"}:
        return "ollama", "real_local"
    if provider in {"openai_compatible", "http", "python"}:
        return provider, "real_api"
    return "mock", "mock"


def _run_in_background(job_id: str) -> None:
    try:
        run_job(job_id)
    except EvaluationJobConflictError:
        pass  # Canceled, or claimed by another request, while waiting for the worker.
    except Exception:  # noqa: BLE001 - run_job persists the failure; keep the worker alive
        logger.exception("Background evaluation failed for job %s", job_id)


def run_job_and_wait(job_id: str) -> EvaluationJobRunResult:
    """Runs on the one worker like every other job, after the ones ahead of it, and returns or raises what `run_job` does."""
    return _submit(run_job, job_id).result()


def start_job(job_id: str) -> EvaluationJob:
    """Queue a draft (a queued job stays queued) and schedule it; returns before execution."""
    job = get_job(job_id)
    if job.status in {"draft", "queued"} and not job.linked_run_id and not job.dataset_snapshot:
        raise ValueError("This job was created before dataset snapshots existed. Duplicate it to freeze current inputs.")
    queued = queue_job(job_id)
    _submit(_run_in_background, job_id)
    return queued


def schedule_queued_jobs(max_jobs: int = 10) -> EvaluationJobQueueScheduleResult:
    """Schedule the oldest queued jobs on the worker; already-scheduled ones lose the claim and skip."""
    effective_max = max(1, int(max_jobs))
    queued_jobs = list_evaluation_jobs(limit=effective_max, status="queued", sort_by="queued_at", sort_order="asc")
    for job in queued_jobs:
        _submit(_run_in_background, job.job_id)
    return EvaluationJobQueueScheduleResult(
        requested_max_jobs=effective_max, scheduled_count=len(queued_jobs), job_ids=[job.job_id for job in queued_jobs])


def queue_job(job_id: str) -> EvaluationJob:
    job = get_job(job_id)
    if job.linked_run_id:
        raise EvaluationJobConflictError(f"Evaluation job cannot be queued after execution: {job_id}")
    if job.status in {"running", "completed", "failed", "canceled"}:
        raise EvaluationJobConflictError(f"Evaluation job cannot be queued from status={job.status}: {job_id}")
    if job.status == "queued":
        return job
    queued = _update_job_transition(job_id, status="queued", queued_at=datetime.now(timezone.utc), expected_statuses=("draft",))
    if queued is None:
        raise EvaluationJobNotFoundError(f"Evaluation job not found after queue update: {job_id}")
    return queued


def process_queued_jobs(max_jobs: int = 10) -> EvaluationJobQueueProcessResult:
    effective_max = max(1, int(max_jobs))
    queued_jobs = list_evaluation_jobs(
        limit=effective_max,
        status="queued",
        sort_by="queued_at",
        sort_order="asc",
    )
    results: list[EvaluationJobRunResult] = []
    failures = []
    for job in queued_jobs:
        try:
            results.append(run_job_and_wait(job.job_id))
        except EvaluationJobConflictError:
            continue  # Another request claimed or canceled this queued job.
        except Exception as exc:
            failures.append({"job_id": job.job_id, "error": str(exc)[:1000]})
    return EvaluationJobQueueProcessResult(
        requested_max_jobs=effective_max,
        processed_count=len(results) + len(failures),
        results=results,
        failures=failures,
    )


def queue_stats() -> EvaluationJobQueueStatsResult:
    counts = evaluation_job_status_counts()
    total = sum(counts.values())
    return EvaluationJobQueueStatsResult(total=total, by_status=counts)


def cancel_job(job_id: str, reason: str = "") -> EvaluationJob:
    """Cancel a draft/queued job, or ask a run executing in this process to stop after its current attempt."""
    job = get_job(job_id)
    if job.status == "running":
        deadline = time.monotonic() + 1.0  # claim commits just before progress is registered
        while True:
            with _progress_lock:
                active = job_id in _progress
                if active:
                    _stop_requests.setdefault(job_id, reason.strip() or "Stopped by user.")
            if active or time.monotonic() >= deadline:
                break
            time.sleep(0.02)
        if not active:
            raise EvaluationJobConflictError(f"Evaluation job is not executing in this API process; it cannot be stopped here: {job_id}")
        return job
    if job.status in {"completed", "failed"} or job.linked_run_id:
        raise EvaluationJobConflictError(f"Evaluation job cannot be canceled from status={job.status}: {job_id}")
    if job.status == "canceled":
        return job

    cancel_reason = reason.strip() or "Canceled by user."
    canceled = _update_job_transition(
        job_id,
        status="canceled",
        failure_reason=cancel_reason[:1000],
        expected_statuses=("draft", "queued"),
        completed_at=datetime.now(timezone.utc),
    )
    if canceled is None:
        raise EvaluationJobNotFoundError(f"Evaluation job not found after cancel update: {job_id}")
    return canceled


def _update_job_transition(job_id: str, **updates: Any) -> EvaluationJob | None:
    """Translate conditional-update rejection and competing writes consistently."""
    try:
        return update_evaluation_job(job_id, **updates)
    except duckdb.TransactionException as exc:
        if "conflict" in str(exc).lower():
            raise EvaluationJobConflictError("Job state changed; reload before retrying this action.") from exc
        raise
    except ValueError as exc:
        raise EvaluationJobConflictError(str(exc)) from exc


def get_job_summary(job_id: str) -> EvaluationJobSummaryResult:
    job = get_job(job_id)
    run_id = _require_run_id(job)
    run_report = run_report_workflow(run_id)
    return EvaluationJobSummaryResult(
        job=job,
        report=run_report.report,
    )


def get_job_failed_cases(job_id: str, limit: int = 200, offset: int = 0, error_type: str | None = None,
                         category: str | None = None) -> EvaluationJobFailedCasesResult:
    job = get_job(job_id)
    run_id = _require_run_id(job)
    effective_offset = max(0, int(offset))
    results = fetch_results_for_run(run_id)
    failed = [result for result in results if not result.is_correct
              and (error_type is None or result.error_type == error_type)
              and (category is None or (result.category or "unknown") == category)]
    failed_sorted = sorted(
        failed,
        key=lambda result: (result.score, result.latency_ms, result.test_case_id, result.attempt_index),
    )
    paged = failed_sorted[effective_offset : effective_offset + limit]
    items = [
        EvaluationJobFailedCase(
            test_case_id=result.test_case_id,
            attempt_index=result.attempt_index,
            category=result.category,
            test_source=result.test_source,
            oracle_type=result.oracle_type,
            expected_answer=result.expected_answer,
            actual_answer=result.actual_answer,
            is_correct=result.is_correct,
            score=result.score,
            error_type=result.error_type,
            explanation=result.explanation,
            latency_ms=result.latency_ms,
        )
        for result in paged
    ]
    return EvaluationJobFailedCasesResult(
        total=len(failed_sorted),
        limit=limit,
        offset=effective_offset,
        items=items,
    )


def get_job_traces(
    job_id: str,
    limit: int = 200,
    offset: int = 0,
    only_failed: bool = True,
    test_case_id: str | None = None,
    include_target_result: bool = False,
) -> EvaluationJobTracesResult:
    job = get_job(job_id)
    run_id = _require_run_id(job)
    normalized_test_case_id = (test_case_id or "").strip() or None
    effective_offset = max(0, int(offset))
    total, items = fetch_traces_page(
        run_id=run_id,
        only_failed=only_failed,
        test_case_id=normalized_test_case_id,
        max_rows=limit,
        offset=effective_offset,
        include_target_result=include_target_result,
    )
    return EvaluationJobTracesResult(
        total=total,
        limit=limit,
        offset=effective_offset,
        items=items,
    )


def get_job_report_payload(job_id: str, locale: str = DEFAULT_LOCALE) -> EvaluationJobReportPayload:
    job = get_job(job_id)
    run_id = _require_run_id(job)
    run_report: RunReportResult = run_report_workflow(run_id)
    markdown_report = append_job_context(render_markdown_report(run_report, locale), job, locale)
    return EvaluationJobReportPayload(
        job=job,
        run_id=run_id,
        markdown_report=markdown_report,
        report=run_report.report,
    )


def get_job_client_report_payload(job_id: str, failed_case_limit: int = 20,
                                  locale: str = DEFAULT_LOCALE) -> EvaluationJobClientReportPayload:
    job = get_job(job_id)
    run_id = _require_run_id(job)
    run_report: RunReportResult = run_report_workflow(run_id)
    markdown_report = append_job_context(render_markdown_report(run_report, locale), job, locale)
    failed_cases = get_job_failed_cases(job_id, limit=failed_case_limit, offset=0)
    return EvaluationJobClientReportPayload(
        job=job,
        run_id=run_id,
        generated_at=datetime.now(timezone.utc),
        report=run_report.report,
        failed_case_total=failed_cases.total,
        failed_cases_sample=failed_cases.items,
        markdown_report=markdown_report,
    )


def get_job_failed_cases_csv(job_id: str) -> str:
    return export_failed_cases_csv(_require_run_id(get_job(job_id)))


def _require_run_id(job: EvaluationJob) -> str:
    run_id = (job.linked_run_id or "").strip()
    if not run_id:
        raise ValueError(f"Evaluation job is not completed yet: {job.job_id}")
    return run_id


_MODEL_LABEL_PATTERN = r"[A-Za-z0-9][A-Za-z0-9._:/-]*"


def validate_input_path(input_path: str) -> None:
    if input_path.startswith(SET_PREFIX):
        return
    try:
        path = resolve_input_path(input_path)
        if not path.is_file() or path.suffix.lower() not in {".jsonl", ".csv"}:
            raise ValueError("Dataset must be a JSONL or CSV file.")
    except FileNotFoundError as exc:
        raise ValueError(str(exc)) from exc


def check_requested_path(input_path: str | None) -> None:
    """A request may name a test set, a file in the data folder or a dataset of llmrel.yaml, not every file the server can read."""
    if input_path is None or input_path.startswith(SET_PREFIX):
        return
    config = loaded_config()
    try:
        path = resolve_input_path(input_path).resolve()
        allowed = any(path.is_relative_to(folder.resolve()) for folder in DATA_DIRS) or any(
            path == Path(dataset.path).resolve() for dataset in (config.datasets if config else []))
    except FileNotFoundError:
        allowed = False
    if not allowed:
        raise ValueError(f"Input file not found: {input_path}. Upload it as a test set, list it under datasets in llmrel.yaml, or put it into the data folder.")


def _validate_job_create_payload(payload: EvaluationJobCreate) -> None:
    validate_input_path(payload.input_path)
    _validate_model_choice(payload.provider, payload.model_name)
    _validate_model_version(payload.model_version)


def _validate_model_version(version: str) -> None:
    if version and (len(version) > 64 or not re.fullmatch(_MODEL_LABEL_PATTERN, version)):
        raise ValueError("Invalid model_version; use a short label such as 0.01 or v2-rag (max 64 characters).")


def _validate_model_choice(provider: str, model_name: str) -> None:
    if provider not in {"mock", "ollama", "local", "openai_compatible", "http", "python"}:
        raise ValueError(f"Unsupported provider: {provider}")
    if provider == "mock" and model_name not in {"mock-baseline", "mock-noisy", "mock-failing"}:
        raise ValueError("Unsupported mock model.")
    if provider != "mock" and not model_name.strip():
        raise ValueError(f"model_name is required when provider={provider}")
    if provider != "mock" and not re.fullmatch(_MODEL_LABEL_PATTERN, model_name):
        raise ValueError("Invalid model identifier; use a model tag such as llama3.2:1b.")


def _rollback_quietly(conn: duckdb.DuckDBPyConnection) -> None:
    """Roll back if a transaction is open; never replace the error being handled."""
    try:
        conn.execute("ROLLBACK")
    except duckdb.Error:
        pass


def _finish_run(run_id: str, status: str) -> None:
    conn = get_connection()
    try:
        conn.execute("UPDATE test_runs SET status=?, finished_at=? WHERE id=?",
                     [status, datetime.now(timezone.utc), run_id])
    finally:
        conn.close()


def recover_interrupted_jobs() -> int:
    """Called once at startup of the single supported DB-owning API process."""
    conn = get_connection()
    now = datetime.now(timezone.utc)
    try:
        conn.execute("BEGIN TRANSACTION")
        rows = conn.execute("UPDATE evaluation_jobs SET status='failed', "
                            "failure_reason='Backend stopped during execution; retry as a new job.', "
                            "completed_at=?, updated_at=? WHERE status='running' RETURNING linked_run_id",
                            [now, now]).fetchall()
        conn.execute("UPDATE test_runs SET status='failed', finished_at=? WHERE status='running'", [now])
        conn.execute("COMMIT")
        return len(rows)
    except Exception:
        _rollback_quietly(conn)
        raise
    finally:
        conn.close()
