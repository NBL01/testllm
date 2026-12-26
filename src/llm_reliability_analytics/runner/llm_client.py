from __future__ import annotations

import json
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Literal


RECOMMENDED_OLLAMA_MODELS: list[str] = [
    "llama3.2:1b",
    "qwen2.5:0.5b",
    "qwen2.5:1.5b",
    "gemma2:2b",
]

OPTIONAL_OLLAMA_MODELS: list[str] = [
    "llama3.2:3b",
    "phi3",
]

DEFAULT_LOCAL_MODEL = RECOMMENDED_OLLAMA_MODELS[0]


class LLMClientError(RuntimeError):
    """Base error for model client failures."""

    generation: LLMGeneration | None = None  # what the target returned before the failure, when it answered


class LLMServiceUnavailableError(LLMClientError):
    """Raised when the local model service is unavailable."""


class LLMModelNotFoundError(LLMClientError):
    """Raised when the selected model is not available."""


class LLMRequestError(LLMClientError):
    """Raised for request/response failures that are not connectivity issues."""


class LLMConnectionError(LLMServiceUnavailableError):
    """The provider could not be reached at all, as opposed to answering slowly."""


class LLMAuthenticationError(LLMRequestError):
    """The provider rejected the configured credentials."""


# Configuration/environment failures say nothing about model quality: a run aborts on them
# instead of recording every remaining attempt as a failure.
FATAL_PROVIDER_ERRORS = (LLMConnectionError, LLMModelNotFoundError, LLMAuthenticationError)


@dataclass(slots=True)
class LLMGeneration:
    text: str
    latency_ms: float | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    raw: str | None = None
    contexts: list[Any] | None = None
    tool_calls: list[Any] | None = None
    overhead_ms: float = 0.0  # time the tester added after the answer; never part of the latency


class BaseLLMClient(ABC):
    """Simple client interface used by the batch runner."""

    last_response: str | None = None  # text of the latest generation response, when the client keeps it

    @abstractmethod
    def generate(self, prompt: str) -> str:
        """Generate one text output for a prompt."""

    def generate_with_metadata(self, prompt: str, seed: int | None = None) -> LLMGeneration:
        """Default metadata wrapper for clients that only return text; ignores `seed`."""
        return LLMGeneration(text=self.generate(prompt), latency_ms=None)


def resolve_execution_mode(provider: str, mode: str) -> Literal["mock", "real_local", "real_api"]:
    normalized_provider = provider.strip().lower()
    normalized_mode = mode.strip().lower()

    if normalized_provider in {"openai_compatible", "http", "python"}:
        return "real_api"

    if normalized_provider in {"ollama", "local"}:
        return "real_local"

    if normalized_mode in {"real_local", "real"}:
        return "real_local"
    if normalized_mode == "mock":
        return "mock"
    return "mock"


def streamed_documents(text: str) -> list[Any]:
    """The JSON of every event of a streamed reply: `data:` lines, or one JSON per line."""
    lines = [line.strip() for line in text.split("\n")]
    if any(line.startswith("data:") for line in lines):
        lines = [line.removeprefix("data:").strip() for line in lines if line.startswith("data:")]
    return [json.loads(line) for line in lines if line and line != "[DONE]"]
