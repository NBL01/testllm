"""What the model server says about itself; every probe is best effort and never fails a run."""

from __future__ import annotations

import hashlib
import json
from typing import Any

import httpx

from llm_reliability_analytics.models.config import TargetConfig
from llm_reliability_analytics.runner.http_target import HttpTargetClient
from llm_reliability_analytics.runner.llm_client import BaseLLMClient
from llm_reliability_analytics.runner.ollama_client import OllamaLLMClient
from llm_reliability_analytics.runner.openai_compatible_client import OpenAICompatibleClient
from llm_reliability_analytics.runner.python_target import PythonTargetClient
from llm_reliability_analytics.runner.recorder import RecordedClient

TIMEOUT_SECONDS = 5.0
TEXT_LIMIT = 200


class _Probe:
    """GETs against one server; failures are collected as "path: reason", never with a URL or body."""

    def __init__(self, api_key: str = "") -> None:
        self.api_key = api_key
        self.errors: list[str] = []

    def get(self, base: str, path: str) -> dict[str, Any] | None:
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        try:
            response = httpx.get(f"{base}{path}", headers=headers, timeout=TIMEOUT_SECONDS, follow_redirects=False)
            if not response.is_success:
                return self.fail(path, f"HTTP {response.status_code}")
            payload = response.json()
        except (httpx.HTTPError, httpx.InvalidURL, ValueError, RecursionError) as exc:
            return self.fail(path, type(exc).__name__)
        return payload if isinstance(payload, dict) else self.fail(path, "unexpected response")

    def fail(self, path: str, reason: str) -> None:
        self.errors.append(f"{path}: {reason}")

    def text(self, value: Any) -> str | None:
        if not isinstance(value, str):
            return None
        return (value.replace(self.api_key, "[redacted]") if self.api_key else value)[:TEXT_LIMIT]


def _count(value: Any) -> int | None:
    return value if type(value) is int else None


def _ollama(probe: _Probe, root: str, model: str) -> dict[str, Any]:
    facts: dict[str, Any] = {}
    version = probe.get(root, "/api/version")
    if version is not None:
        facts["server_version"] = probe.text(version.get("version"))
        if facts["server_version"] is None:
            probe.fail("/api/version", "unexpected response")
    tags = probe.get(root, "/api/tags")
    if tags is None:
        return facts
    models = tags.get("models")
    if not isinstance(models, list):
        probe.fail("/api/tags", "unexpected response")
        return facts
    named = {entry["name"]: entry for entry in models if isinstance(entry, dict) and isinstance(entry.get("name"), str)}
    entry = named.get(model) or named.get(f"{model}:latest")
    if entry is None:
        probe.fail("/api/tags", "model not listed")
        return facts
    details = entry.get("details") if isinstance(entry.get("details"), dict) else {}
    facts["digest"] = probe.text(entry.get("digest"))
    facts["quantization"] = probe.text(details.get("quantization_level"))
    return facts


def _openai_compatible(probe: _Probe, base_url: str, model: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """(facts from /models, facts from the server's native endpoints)."""
    listed: dict[str, Any] = {"server_kind": "unknown"}
    payload = probe.get(base_url, "/models")
    if payload is None:
        return listed, {}
    data = payload.get("data")
    entries = [entry for entry in data if isinstance(entry, dict)] if isinstance(data, list) else []
    if not entries:
        probe.fail("/models", "unexpected response")
        return listed, {}
    match = next((entry for entry in entries if entry.get("id") == model), None)
    owned_by = (match or entries[0]).get("owned_by")
    root = base_url.removesuffix("/v1")
    if owned_by == "vllm":
        listed = {"server_kind": "vllm", "model_root": probe.text((match or {}).get("root")),
                  "context_len": _count((match or {}).get("max_model_len"))}
        version = probe.get(root, "/version")
        return listed, {} if version is None else {"server_version": probe.text(version.get("version"))}
    if owned_by == "llamacpp":
        listed = {"server_kind": "llamacpp"}
        props = probe.get(root, "/props")
        if props is None:
            return listed, {}
        settings = props.get("default_generation_settings")
        return listed, {"server_version": probe.text(props.get("build_info")), "model_root": probe.text(props.get("model_path")),
                        "context_len": _count(settings.get("n_ctx")) if isinstance(settings, dict) else None}
    if owned_by == "library":
        return {"server_kind": "ollama"}, _ollama(probe, root, model)
    return {**listed, "owned_by": probe.text(owned_by)}, {}


def probe_fingerprint(client: BaseLLMClient, target: TargetConfig | None) -> dict[str, Any] | None:
    """Server kind and build details for a real provider; None for the mock."""
    if isinstance(client, RecordedClient):
        client = client.inner
    if isinstance(client, HttpTargetClient | PythonTargetClient):
        kind = "http" if isinstance(client, HttpTargetClient) else "python"
        probe, listed, native, model = _Probe(), {"server_kind": kind}, {}, client.model_name
    elif isinstance(client, OllamaLLMClient):
        probe, model = _Probe(), client.model_name
        listed, native = {"server_kind": "ollama"}, _ollama(probe, client.base_url.rstrip("/"), model)
    elif isinstance(client, OpenAICompatibleClient):
        probe, model = _Probe(client.api_key), client.model_name
        listed, native = _openai_compatible(probe, client.base_url, model)
    else:
        return None
    native = {name: value for name, value in native.items() if value is not None}
    facts = {**listed, **native, "model_as_sent": model, "weak": not native}
    if target is not None:
        left_out = dict.fromkeys(("id", "model_version", "settings", "recorder_upstream", "telemetry_wait"), True)
        # Options added later count only when set, so the hash of an older definition stays the same.
        left_out |= {} if target.extra_body else {"extra_body": True}
        left_out |= {} if target.http is None or target.http.response.missing_is_empty else {"http": {"response": {"missing_is_empty": True}}}
        definition = json.dumps(target.model_dump(mode="json", exclude=left_out), sort_keys=True, separators=(",", ":"))
        facts["target_sha256"] = hashlib.sha256(definition.encode()).hexdigest()
    if probe.errors:
        facts["probe_errors"] = probe.errors
    return {name: value for name, value in facts.items() if value is not None}


def add_response_model(fingerprint: dict[str, Any], client: BaseLLMClient) -> None:
    """The model name the server put into its latest generation response, when it did."""
    try:
        model = json.loads(client.last_response or "").get("model")
    except (ValueError, RecursionError, AttributeError):
        return
    if isinstance(model, str):
        fingerprint["response_model"] = model[:TEXT_LIMIT]
