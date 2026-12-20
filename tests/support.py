"""Helpers shared by the target test files."""

from pathlib import Path

import duckdb
import pytest

RAW = Path(__file__).resolve().parents[1] / "data" / "raw"


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(tmp_path / "targets.duckdb"))
    monkeypatch.setenv("no_proxy", "127.0.0.1")


def use_config(monkeypatch, path: Path) -> None:
    monkeypatch.setenv("LLM_RELIABILITY_CONFIG", str(path))


def everything_stored(db: Path) -> str:
    conn = duckdb.connect(str(db), read_only=True)
    try:
        tables = [row[0] for row in conn.execute("SELECT table_name FROM information_schema.tables").fetchall()]
        return "".join(repr(conn.execute(f'SELECT * FROM "{table}"').fetchall()) for table in tables)
    finally:
        conn.close()
