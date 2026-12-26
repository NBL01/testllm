"""Studies: one comparable job per candidate on one frozen dataset, and the recommendation computed on read."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from llm_reliability_analytics.analytics.comparison import eligibility
from llm_reliability_analytics.analytics.recommendation import recommend
from llm_reliability_analytics.ingestion.config_loader import config_file, loaded_config
from llm_reliability_analytics.models.config import Provider, Settings
from llm_reliability_analytics.storage.evaluation_job_repository import (
    EvaluationJob,
    EvaluationJobCreate,
    first_run_facts,
    list_study_jobs,
    list_study_rows,
)
from llm_reliability_analytics.workflow.evaluation_jobs import (
    _apply_target,
    _validate_job_create_payload,
    create_job,
    duplicate_job,
    get_run_evidence,
    job_progress,
    start_job,
)

DEFAULT_REPEATS = 3
OPEN_STATUSES = {"draft", "queued", "running"}


class StudyNotFoundError(ValueError):
    """Raised when no job belongs to the study id."""


class StudyCandidate(BaseModel):
    """A configured target, or (without a config) a built-in provider and model."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    target_id: str | None = None
    provider: Provider | None = None
    model_name: str | None = None
    model_version: str = ""
    settings: Settings | None = None


class StudyCreate(EvaluationJobCreate):
    """Job settings shared by every candidate; the provider, model and target come from `candidates`."""

    candidates: list[StudyCandidate] = Field(min_length=2, max_length=10)


class StudyJob(BaseModel):
    job_id: str
    label: str
    provider: str
    model_name: str
    model_version: str
    target_id: str | None
    status: str
    failure_reason: str | None
    progress_done: int | None = None
    progress_total: int | None = None


class Study(BaseModel):
    study_id: str
    created_at: datetime
    input_path: str
    dataset_version: str | None
    cases: int
    repeat_count: int
    temperature: float
    total_calls: int
    started: bool
    finished: bool
    jobs: list[StudyJob]
    issues: list[str] = []
    recommendation: dict[str, Any] | None = None


class StudySummary(BaseModel):
    study_id: str
    created_at: datetime
    input_path: str
    dataset_version: str | None
    candidates: list[str]
    open_jobs: int


class Guide(BaseModel):
    """First-run steps with their state, and the request that runs the demo."""

    steps: dict[str, bool]
    latest_completed_job_id: str | None
    demo_job: dict[str, Any] | None


def _candidate_payload(payload: StudyCreate, candidate: StudyCandidate) -> EvaluationJobCreate:
    fields = {name: getattr(payload, name) for name in payload.model_fields_set
              if name not in {"candidates", "provider", "model_name", "model_version", "target_id"}}
    return EvaluationJobCreate(**fields, **candidate.model_dump(exclude_none=True))


def _with_repeats(payload: StudyCreate) -> StudyCreate:
    if "repeat_count" not in payload.model_fields_set:
        config = loaded_config()
        configured = config.defaults.repeat_count if config else 1
        payload = payload.model_copy(update={"repeat_count": configured if configured >= 2 else DEFAULT_REPEATS})
    if payload.repeat_count < 2:
        raise ValueError("A study needs repeat_count 2 or more, so that differences can be told from noise.")
    return payload


def create_study(payload: StudyCreate) -> Study:
    """Stores one draft per candidate; nothing is sent until the study starts, so the call count can be shown first."""
    payload = _with_repeats(payload)
    # Every candidate is validated before the first job is stored.
    resolved = [_apply_target(_candidate_payload(payload, candidate)) for candidate in payload.candidates]
    for item in resolved:
        _validate_job_create_payload(item)
    if len({(item.target_id, item.provider, item.model_name, item.model_version) for item in resolved}) != len(resolved):
        raise ValueError("Candidates must differ in target, model or version label; name each group of settings with its own label.")
    if len({item.provider == "mock" for item in resolved}) > 1:
        raise ValueError("Mock and real candidates cannot be compared in one study.")

    study_id = str(uuid4())
    first = create_job(_candidate_payload(payload, payload.candidates[0]), study_id=study_id)
    for candidate, item in zip(payload.candidates[1:], resolved[1:]):
        # "n/a" keeps an unlabelled built-in model from inheriting the first candidate's label.
        version = candidate.model_version or ("" if candidate.target_id else "n/a")
        duplicate_job(first.job_id, candidate.provider, candidate.model_name, version, candidate.target_id, study_id, item.settings)
    return get_study(study_id)


def start_study(study_id: str) -> Study:
    for job in get_study(study_id).jobs:
        if job.status == "draft":
            start_job(job.job_id)
    return get_study(study_id)


def _latest_per_candidate(jobs: list[EvaluationJob]) -> list[EvaluationJob]:
    """A retried candidate replaces its failed job; jobs come oldest first."""
    return list({(job.target_id, job.provider, job.model_name, job.model_version): job for job in jobs}.values())


def _study_job(job: EvaluationJob) -> StudyJob:
    done, total, _ = job_progress(job.job_id) or (None, None, False)
    version = "" if job.model_version == "n/a" else f" \u00b7 {job.model_version}"
    return StudyJob(label=f"{job.target_id or job.model_name}{version}", progress_done=done, progress_total=total,
                    **job.model_dump(include={"job_id", "provider", "model_name", "model_version", "target_id",
                                              "status", "failure_reason"}))


def get_study(study_id: str) -> Study:
    jobs = _latest_per_candidate(list_study_jobs(study_id))
    if not jobs:
        raise StudyNotFoundError(f"Study not found: {study_id}")
    first = jobs[0]
    study = Study(study_id=study_id, created_at=first.created_at, input_path=first.input_path,
                  dataset_version=first.dataset_version, cases=len(first.dataset_snapshot), repeat_count=first.repeat_count,
                  temperature=first.temperature, total_calls=len(first.dataset_snapshot) * first.repeat_count * len(jobs),
                  started=any(job.status != "draft" for job in jobs),
                  finished=all(job.status not in OPEN_STATUSES for job in jobs),
                  jobs=[_study_job(job) for job in jobs])
    if not study.finished:
        return study
    evidence = {job.job_id: get_run_evidence(job.linked_run_id) for job in jobs if job.status == "completed" and job.linked_run_id}
    results = {job_id: rows for job_id, (_, rows) in evidence.items()}
    if len(evidence) > 1:
        study.issues = eligibility({job_id: run for job_id, (run, _) in evidence.items()}, results)["issues"]
    if evidence and not study.issues:
        study.recommendation = recommend(results)
    return study


def list_studies(limit: int = 50) -> list[StudySummary]:
    return [StudySummary(**row) for row in list_study_rows(limit)]


def first_run_guide() -> Guide:
    facts = first_run_facts()
    config = loaded_config()
    targets = config.targets if config else []
    demo_job: dict[str, Any] | None = {"input_path": "data/raw/curated_realistic_v2.jsonl", "repeat_count": 3}
    if not config_file():
        demo_job |= {"provider": "mock", "model_name": "mock-baseline"}
    else:
        mock = next((target.id for target in targets if target.provider == "mock"), None)
        demo_job = demo_job | {"target_id": mock} if mock else None
    return Guide(
        steps={
            "demo_run": facts["latest_completed_job_id"] is not None,
            "configure_target": facts["real_run"] or any(target.provider != "mock" for target in targets),
            "real_run": facts["real_run"],
            "ask_advisor": facts["study"],
        },
        latest_completed_job_id=facts["latest_completed_job_id"], demo_job=demo_job)
