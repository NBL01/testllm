from __future__ import annotations

from dataclasses import dataclass, field
import os
from typing import Any

import httpx

from llm_reliability_analytics.models.config import SAVED_KEY, TargetConfig
from llm_reliability_analytics.runner.llm_client import (
    BaseLLMClient,
    LLMAuthenticationError,
    LLMConnectionError,
    LLMGeneration,
    LLMModelNotFoundError,
    LLMRequestError,
    LLMServiceUnavailableError,
)
from llm_reliability_analytics.runner.resend import send

BASE_URL_ENV = "LLM_RELIABILITY_OPENAI_BASE_URL"
API_KEY_ENV = "LLM_RELIABILITY_OPENAI_API_KEY"
# Local-first default: Ollama's OpenAI-compatible endpoint, never a paid service.
DEFAULT_BASE_URL = "http://127.0.0.1:11434/v1"


def configured_base_url() -> str:
    return os.getenv(BASE_URL_ENV, "").strip().rstrip("/") or DEFAULT_BASE_URL


def resolve_endpoint(target: TargetConfig) -> dict[str, str]:
    """Client keyword arguments for a configured target; the key is read from its env var now and never stored."""
    where = f"targets.{target.id}.api_key_env"
    if target.saved_key:
        return {"base_url": target.base_url or configured_base_url(), "api_key": target.saved_key, "key_source": SAVED_KEY}
    if target.api_key_env:
        var, key_source = target.api_key_env, f"{target.api_key_env} ({where})"
    elif target.base_url:  # The global key is only for the global endpoint; never send it to a configured host.
        var, key_source = None, where
    else:
        var, key_source = API_KEY_ENV, API_KEY_ENV
    api_key = os.getenv(var, "").strip() if var else ""
    if target.api_key_env and not api_key:
        raise ValueError(f"{where}: environment variable {var} is not set")
    if not (api_key.isascii() and api_key.isprintable()):
        raise ValueError(f"{where}: environment variable {var} must hold a printable ASCII key")
    return {"base_url": target.base_url or configured_base_url(), "api_key": api_key, "key_source": key_source}


@dataclass
class OpenAICompatibleClient(BaseLLMClient):
    """Client for OpenAI-compatible chat-completions endpoints."""

    model_name: str
    temperature: float = 0.0
    max_output_tokens: int = 128
    timeout_seconds: float = 30.0
    top_p: float | None = None
    system_prompt: str = ""
    # Base URL and key come only from the server environment or server config, never from request payloads.
    base_url: str = field(default_factory=configured_base_url)
    api_key: str = field(default_factory=lambda: os.getenv(API_KEY_ENV, "").strip(), repr=False)
    key_source: str = API_KEY_ENV
    extra_body: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.base_url = self.base_url.strip().rstrip("/")
        self.api_key = self.api_key.strip()

    def generate(self, prompt: str) -> str:
        return self.generate_with_metadata(prompt).text

    def generate_with_metadata(self, prompt: str, seed: int | None = None) -> LLMGeneration:
        request_payload = {
            **self.extra_body,
            "model": self.model_name,
            "messages": [*([{"role": "system", "content": self.system_prompt}] if self.system_prompt else []),
                         {"role": "user", "content": prompt}],
            "temperature": float(self.temperature),
            "max_tokens": int(self.max_output_tokens),
            "stream": False,
        }
        if seed is not None:
            request_payload["seed"] = seed
        if self.top_p is not None:
            request_payload["top_p"] = float(self.top_p)
        headers: dict[str, str] = {}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        self.last_response = None
        try:
            with httpx.Client(timeout=self.timeout_seconds) as client:
                response, tries = send(lambda: client.post(f"{self.base_url}/chat/completions", json=request_payload, headers=headers))
        except httpx.ConnectError as exc:
            raise LLMConnectionError(
                f"OpenAI-compatible endpoint is not reachable at {self.base_url}."
            ) from exc
        except httpx.TimeoutException as exc:
            raise LLMServiceUnavailableError(
                "OpenAI-compatible request timed out. Check server load or increase timeout."
            ) from exc
        except httpx.HTTPError as exc:
            raise LLMRequestError(f"OpenAI-compatible request failed: {exc}") from exc

        response_text = response.text
        if self.api_key:
            response_text = response_text.replace(self.api_key, "[redacted]")
        self.last_response = response_text

        if response.status_code in (401, 403):
            raise LLMAuthenticationError(
                f"OpenAI-compatible endpoint rejected credentials (HTTP {response.status_code}); set {self.key_source}."
            )
        if response.status_code == 404:
            raise LLMModelNotFoundError(
                f"HTTP 404 from {self.base_url}/chat/completions: wrong address, or no model '{self.model_name}' there: {response_text[:500]}"
            )
        if response.status_code >= 400:
            raise LLMRequestError(
                f"{self.base_url}/chat/completions returned HTTP {response.status_code}: {response_text[:500]}"
            )

        try:
            payload = response.json()
        except ValueError as exc:
            raise LLMRequestError("OpenAI-compatible response was not valid JSON.") from exc

        if (
            not isinstance(payload, dict)
            or not isinstance(payload.get("choices"), list)
            or not payload["choices"]
            or not isinstance(payload["choices"][0], dict)
            or not isinstance(payload["choices"][0].get("message"), dict)
            or not isinstance(payload["choices"][0]["message"].get("content") or "", str)
        ):
            raise LLMRequestError(
                "OpenAI-compatible response must contain choices[0].message.content text."
            )

        first_choice = payload["choices"][0]
        # null/empty content (e.g. finish_reason "length") is an empty answer for the oracles to score.
        text = (first_choice["message"].get("content") or "").strip()

        # Ponytail: latency_ms is left None because the runner measures wall-clock latency itself; upgrade path is extracting server timing headers if provided.
        usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else None
        return LLMGeneration(
            text=text,
            latency_ms=None,
            metadata={
                "usage": usage,
                "finish_reason": first_choice.get("finish_reason"),
                "tries": tries,
            },
        )
