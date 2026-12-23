"""Test sets kept in the app: every save is a new version, so a result always points at the exact cases it used."""

from __future__ import annotations

import io
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from llm_reliability_analytics.ingestion.loader import parse_test_cases, validate_rows
from llm_reliability_analytics.models.domain import TestCase, TestResult
from llm_reliability_analytics.storage.test_set_repository import (
    TestSet,
    TestSetCases,
    TestSetVersion,
    add_test_set_version,
    get_test_set,
    list_test_set_versions,
    list_test_sets,  # noqa: F401 - for the API
    parse_set_path,
)
from llm_reliability_analytics.workflow.evaluation_jobs import get_job, load_cases, usable_cases, validate_input_path
from llm_reliability_analytics.workflow.service import rule_is_broken, score_results_with_oracles

RULE_FIELDS = ("oracle_type", "expected_answer", "metadata")
SOURCES = ("cases", "content", "input_path", "job_id")


class TestSetNotFoundError(ValueError):
    """Raised when no test set, or no such version of it, exists."""


class TestSetConflictError(ValueError):
    """Raised when somebody else saved a newer version first."""


class TestSetSave(BaseModel):
    """The new cases of a set, from exactly one source."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    name: str
    based_on: int = Field(default=0, ge=0, description="The newest version you have seen; 0 for a new set. Saving fails when a newer one exists.")
    note: str = Field(default="", max_length=500)
    cases: list[dict[str, Any]] | None = None
    content: str | None = Field(default=None, max_length=20_000_000, description="The text of a JSONL or CSV file.")
    format: Literal["jsonl", "csv"] = "jsonl"
    input_path: str | None = Field(default=None, description="Copy a dataset the server can read, or a version of another set.")
    job_id: str | None = Field(default=None, description="The cases of a job. In a set the job used, only their grading rules are taken over.")

    @field_validator("name")
    @classmethod
    def _usable_name(cls, name: str) -> str:
        if not re.fullmatch(r"\w[^/@\\\x00-\x1f]{0,79}", name):
            raise ValueError("start with a letter or a digit; at most 80 characters, without / \\ or @")
        return name

    @model_validator(mode="after")
    def _one_source(self) -> "TestSetSave":
        if sum(getattr(self, name) is not None for name in SOURCES) != 1:
            raise ValueError(f"give exactly one of {', '.join(SOURCES)}")
        return self


class TestSetDetail(TestSetCases):
    versions: list[TestSetVersion]


def get_test_set_detail(name: str, version: int | None = None) -> TestSetDetail:
    saved = get_test_set(name, version)
    if saved is None:
        raise TestSetNotFoundError(f"Test set not found: {name}" + (f" version {version}" if version else ""))
    return TestSetDetail(**saved.model_dump(), versions=list_test_set_versions(name))


def save_test_set(request: TestSetSave) -> TestSet:
    current = get_test_set(request.name)
    latest = current.version if current else 0
    if latest != request.based_on:
        raise TestSetConflictError(
            f"The test set {request.name} already exists; open it to change it." if not request.based_on
            else f"Version {latest} of {request.name} was saved after you opened version {request.based_on}. Open the latest version and repeat your change.")
    cases = _cases(request, current)
    _refuse_unusable(cases)
    version = latest + 1
    rows = [case.model_dump(mode="json", exclude_none=True) | {"dataset_version": f"{request.name} v{version}"} for case in cases]
    if current and _without_version(rows) == _without_version(current.cases):
        raise ValueError(f"Nothing changed since version {latest}.")
    if not add_test_set_version(request.name, version, rows, request.note):
        raise TestSetConflictError(f"Version {version} of {request.name} was just saved by somebody else. Open it and repeat your change.")
    saved = get_test_set(request.name, version)
    assert saved is not None  # versions are only added
    return saved


def _without_version(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{key: value for key, value in row.items() if key != "dataset_version"} for row in rows]


def _cases(request: TestSetSave, current: TestSetCases | None) -> list[TestCase]:
    if request.cases is not None:
        return usable_cases(*validate_rows(enumerate(request.cases, start=1), request.name))
    if request.content is not None:
        if "\ufffd" in request.content:
            raise ValueError("The file is not in UTF-8. In Excel choose the file type CSV UTF-8 and upload it again.")
        return usable_cases(*parse_test_cases(io.StringIO(request.content.removeprefix("\ufeff"), newline=""), f".{request.format}", request.name))
    if request.input_path is not None:
        validate_input_path(request.input_path)
        return load_cases(request.input_path)
    assert request.job_id is not None  # the model requires one source
    return _cases_of_job(request.job_id, current)


def _cases_of_job(job_id: str, current: TestSetCases | None) -> list[TestCase]:
    job = get_job(job_id)
    if not job.dataset_snapshot:
        raise ValueError("This job was created before test cases were saved with a job.")
    rows = job.dataset_snapshot
    if current is not None:
        used = parse_set_path(job.input_path)
        if used is None or used[0] != current.name:
            raise ValueError(f"This job did not use the test set {current.name}; save its cases under a new name.")
        rules = {row["id"]: row for row in rows}
        if changed := [row["id"] for row in current.cases if row["id"] in rules and row["prompt"] != rules[row["id"]]["prompt"]]:
            raise ValueError(f"The question changed since this job ran, so its rule may not fit: {', '.join(changed[:10])}. Edit the rule in the test set.")
        # A job can use fewer cases than its set, so the others stay as they are.
        rows = [row | {key: rules[row["id"]][key] for key in RULE_FIELDS} if row["id"] in rules else row for row in current.cases]
    return [TestCase.model_validate(row) for row in rows]


def _refuse_unusable(cases: list[TestCase]) -> None:
    for field, name in (("prompt", "question"), ("category", "category")):
        if empty := [case.id for case in cases if not getattr(case, field).strip()]:
            raise ValueError(f"These cases have no {name}: {', '.join(empty[:10])}")
    ready = [case for case in cases if case.status in (None, "approved")]
    # Any answer reaches the rule itself; "0" also passes as JSON and as a number.
    tried = [TestResult(run_id="", test_case_id=case.id, actual_answer="0", is_correct=False, score=0, latency_ms=0) for case in ready]
    score_results_with_oracles(ready, tried)
    if broken := [f"{result.test_case_id}: {result.explanation}" for result in tried if rule_is_broken(result)]:
        raise ValueError("These grading rules cannot be used:\n" + "\n".join(broken[:10]))
