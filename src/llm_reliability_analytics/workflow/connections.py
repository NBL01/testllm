"""Connections saved on the Connect page: the same definition as in `llmrel.yaml`, with the key kept beside it."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from pydantic import BaseModel, Field

from llm_reliability_analytics.ingestion.config_loader import config_file, load_config, parse_config
from llm_reliability_analytics.models.config import TargetConfig
from llm_reliability_analytics.storage.connection_repository import delete_connection as remove_connection, saved_targets, store_connection


class ConnectionSave(BaseModel):
    config: str = Field(max_length=200_000, description="An llmrel.yaml with one target, as the Connect page writes it.")
    key: str = Field(default="", max_length=10_000, repr=False, description="Left empty, the saved key stays as long as the server in the address stays.")


class Connection(BaseModel):
    definition: dict[str, Any]
    has_key: bool


def _shown(target: TargetConfig) -> Connection:
    return Connection(definition=target.model_dump(mode="json", exclude_unset=True), has_key=bool(target.saved_key))


def _server(target: TargetConfig) -> tuple[str, str]:
    address = urlsplit((target.http.url if target.http else target.base_url or "").lower())
    return address.scheme, address.netloc


def list_connections() -> list[Connection]:
    return [_shown(target) for target in saved_targets()]


def save_connection(request: ConnectionSave) -> Connection:
    config = parse_config(request.config, "connection", Path.cwd())
    if len(config.targets) != 1:
        raise ValueError("Save one connection at a time.")
    target, key = config.targets[0], request.key.strip()
    if config_file() and any(target.id == listed.id for listed in load_config(config_file()).targets):
        raise ValueError(f"{target.id} is in llmrel.yaml; change it there or choose another name.")
    if not (key.isascii() and key.isprintable()):
        raise ValueError("The key must be one line of plain characters.")
    previous = next((saved for saved in saved_targets() if saved.id == target.id), None)
    if target.takes_key() and not key and previous and previous.saved_key:
        if _server(previous) != _server(target):
            raise ValueError("The address names another server, so enter the key again.")
        key = previous.saved_key
    target = target.with_key(key if target.takes_key() else "")
    store_connection(target)
    return _shown(target)
