"""Repository for the connections saved in the app. The key has its own column and never becomes part of a definition."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from llm_reliability_analytics.models.config import TargetConfig
from llm_reliability_analytics.storage.db import get_connection, initialize_schema


def _run(sql: str, params: list[Any]) -> list[tuple]:
    initialize_schema()
    conn = get_connection()
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def store_connection(target: TargetConfig) -> None:
    _run("INSERT OR REPLACE INTO connections (id, definition, key, updated_at) VALUES (?, ?, ?, ?)",
         [target.id, target.model_dump_json(exclude_unset=True), target.saved_key, datetime.now(timezone.utc)])


def saved_targets() -> list[TargetConfig]:
    rows = _run("SELECT definition, key FROM connections ORDER BY id", [])
    return [TargetConfig.model_validate(json.loads(definition)).with_key(key) for definition, key in rows]


def delete_connection(target_id: str) -> bool:
    return bool(_run("DELETE FROM connections WHERE id = ? RETURNING id", [target_id]))
