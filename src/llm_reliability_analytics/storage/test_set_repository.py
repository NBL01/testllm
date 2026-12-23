"""Repository for the test sets kept in the app; a saved version never changes."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

import duckdb
from pydantic import BaseModel, Field

from llm_reliability_analytics.storage.db import get_connection, initialize_schema

SET_PREFIX = "set:"


class TestSetVersion(BaseModel):
    version: int
    case_count: int
    note: str
    created_at: datetime


class TestSet(TestSetVersion):
    name: str
    input_path: str = Field(description="What a job puts into input_path to use exactly this version.")


class TestSetCases(TestSet):
    cases: list[dict[str, Any]]


def set_path(name: str, version: int) -> str:
    return f"{SET_PREFIX}{name}@{version}"


def parse_set_path(input_path: str) -> tuple[str, int] | None:
    name, _, version = input_path.removeprefix(SET_PREFIX).rpartition("@")
    return (name, int(version)) if input_path.startswith(SET_PREFIX) and name and version.isdecimal() else None


def add_test_set_version(name: str, version: int, cases: list[dict[str, Any]], note: str) -> bool:
    """False when this version already exists."""
    initialize_schema()
    conn = get_connection()
    try:
        conn.execute("INSERT INTO test_sets (name, version, cases, note, created_at) VALUES (?, ?, ?, ?, ?)",
                     [name, version, json.dumps(cases, ensure_ascii=False), note, datetime.now(timezone.utc)])
        return True
    except (duckdb.ConstraintException, duckdb.TransactionException):
        return False
    finally:
        conn.close()


_COLUMNS = "name, version, json_array_length(cases), note, created_at"


def _fields(row: tuple) -> dict[str, Any]:
    return {**dict(zip(("name", "version", "case_count", "note", "created_at"), row)), "input_path": set_path(row[0], row[1])}


def _select(sql: str, params: list[Any]) -> list[tuple]:
    initialize_schema()
    conn = get_connection()
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def get_test_set(name: str, version: int | None = None) -> TestSetCases | None:
    """One version with its cases; the latest when no version is given."""
    rows = _select(f"SELECT {_COLUMNS}, cases FROM test_sets WHERE name = ? AND version = COALESCE(?, version) ORDER BY version DESC LIMIT 1",
                   [name, version])
    return TestSetCases(**_fields(rows[0]), cases=json.loads(rows[0][5])) if rows else None


def list_test_set_versions(name: str) -> list[TestSetVersion]:
    return [TestSetVersion(**_fields(row)) for row in _select(f"SELECT {_COLUMNS} FROM test_sets WHERE name = ? ORDER BY version DESC", [name])]


def list_test_sets() -> list[TestSet]:
    """The latest version of every set, the one changed last first."""
    return [TestSet(**_fields(row)) for row in _select(
        f"SELECT {_COLUMNS} FROM test_sets QUALIFY row_number() OVER (PARTITION BY name ORDER BY version DESC) = 1 ORDER BY created_at DESC", [])]
