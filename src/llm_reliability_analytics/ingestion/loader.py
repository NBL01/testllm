import csv
import json
import logging
from collections import Counter
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any, TextIO

from pydantic import BaseModel, Field, ValidationError

from llm_reliability_analytics.models.domain import TestCase

logger = logging.getLogger(__name__)

PACKAGE_DIR = Path(__file__).resolve().parents[1]
PROJECT_ROOT = PACKAGE_DIR.parents[1]
DATA_DIRS = (PROJECT_ROOT / "data", PACKAGE_DIR / "data")
RAW_DATA_DIR = PROJECT_ROOT / "data" / "raw"
ADVERSARIAL_DATA_DIR = PROJECT_ROOT / "data" / "adversarial"


class IngestionSummary(BaseModel):
    total_rows: int
    valid_rows: int
    invalid_rows: int
    problems: list[str] = Field(default_factory=list, description="One line per invalid row: where it is and what is wrong.")
    dataset_versions: list[str] = Field(default_factory=list)
    test_source_distribution: dict[str, int] = Field(default_factory=dict)
    category_distribution: dict[str, int] = Field(default_factory=dict)
    oracle_type_distribution: dict[str, int] = Field(default_factory=dict)


def load_test_cases(file_path: str | Path) -> tuple[list[TestCase], IngestionSummary]:
    """Load test cases from a JSONL or CSV file.

    Relative paths are first checked as-is, then under ``data/raw/``.
    """
    path = _resolve_input_path(file_path)
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return parse_test_cases(handle, path.suffix.lower(), path.name)


def parse_test_cases(handle: TextIO, suffix: str, source: str) -> tuple[list[TestCase], IngestionSummary]:
    read_rows = {".jsonl": _jsonl_rows, ".csv": _csv_rows}.get(suffix)
    if read_rows is None:
        raise ValueError(f"Unsupported file format: {suffix}. Use .jsonl or .csv")
    return validate_rows(read_rows(handle), source)


def validate_rows(rows: Iterable[tuple[int, Any]], source: str) -> tuple[list[TestCase], IngestionSummary]:
    """Test cases from numbered rows, each a dict or its JSON text."""
    test_cases: list[TestCase] = []
    problems: list[str] = []
    for line, row in rows:
        try:
            row = json.loads(row) if isinstance(row, str) else row
            test_cases.append(_validate_row(row))
        except (ValueError, TypeError) as exc:
            problems.append(_problem(line, row, exc))
            logger.warning("Skipping invalid row in %s: %s", source, problems[-1])
    return test_cases, _build_ingestion_summary(test_cases, problems)


def resolve_input_path(file_path: str | Path) -> Path:
    """Resolve an input dataset path using the same lookup rules as load_test_cases."""
    return _resolve_input_path(file_path)


def _jsonl_rows(handle: TextIO) -> Iterator[tuple[int, Any]]:
    for line, text in enumerate(handle, start=1):
        if text.strip():
            yield line, text


def _csv_rows(handle: TextIO) -> Iterator[tuple[int, Any]]:
    header = handle.readline()
    handle.seek(0)
    reader = csv.DictReader(handle, delimiter=";" if ";" in header and "," not in header else ",")  # Excel writes ";" in many countries
    for row in reader:
        if any(str(value).strip() for value in row.values() if value is not None):  # spreadsheets export blank trailing rows
            yield reader.line_num, row


def _problem(line: int, row: Any, exc: Exception) -> str:
    reason = str(exc)
    if isinstance(exc, ValidationError):
        reason = "; ".join(f"{'.'.join(map(str, error['loc']))}: {error['msg']}" for error in exc.errors())
    elif isinstance(exc, json.JSONDecodeError):
        reason = f"not valid JSON: {exc.msg} (column {exc.colno})"
    case_id = row.get("id") if isinstance(row, dict) else None
    return f"Line {line}{f' (id {case_id})' if case_id else ''}: {reason}"


def _validate_row(raw_row: Any) -> TestCase:
    if not isinstance(raw_row, dict):
        raise ValueError("Each row must be a JSON object/dict")

    row = dict(raw_row)
    row = {key: value for key, value in row.items() if key is not None}

    if "id" in row and (row["id"] is None or str(row["id"]).strip() == ""):
        row.pop("id")

    for name in ("difficulty", "status", "provenance"):
        if row.get(name) in (None, ""):
            row.pop(name, None)

    row["metadata"] = _parse_metadata(row.get("metadata"))
    return TestCase.model_validate(row)


def _parse_metadata(value: Any) -> dict[str, Any]:
    if value is None or value == "":
        return {}
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError as exc:
            raise ValueError("metadata must be valid JSON when provided as a string") from exc
        if not isinstance(parsed, dict):
            raise ValueError("metadata must decode to a JSON object")
        return parsed
    raise ValueError("metadata must be a dictionary or JSON object string")


def _resolve_input_path(file_path: str | Path) -> Path:
    path = Path(file_path)
    if path.exists():
        return path

    raw_path = RAW_DATA_DIR / path
    if raw_path.exists():
        return raw_path

    adversarial_path = ADVERSARIAL_DATA_DIR / path
    if adversarial_path.exists():
        return adversarial_path

    project_data_path = PROJECT_ROOT / "data" / path
    if project_data_path.exists():
        return project_data_path

    bundled_path = PACKAGE_DIR / path  # the wheel carries the built-in datasets under the same data/... paths
    if bundled_path.exists():
        return bundled_path

    raise FileNotFoundError(f"Input file not found: {file_path}")


def _build_ingestion_summary(test_cases: list[TestCase], problems: list[str]) -> IngestionSummary:
    category_distribution = Counter(test_case.category for test_case in test_cases)
    test_source_distribution = Counter(test_case.test_source.value for test_case in test_cases)
    oracle_type_distribution = Counter(test_case.oracle_type.value for test_case in test_cases)
    dataset_versions = sorted({test_case.dataset_version for test_case in test_cases})

    return IngestionSummary(
        total_rows=len(test_cases) + len(problems),
        valid_rows=len(test_cases),
        invalid_rows=len(problems),
        problems=problems,
        dataset_versions=dataset_versions,
        test_source_distribution=dict(test_source_distribution),
        category_distribution=dict(category_distribution),
        oracle_type_distribution=dict(oracle_type_distribution),
    )
