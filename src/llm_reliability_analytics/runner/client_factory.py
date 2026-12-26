from __future__ import annotations

from typing import Literal

from llm_reliability_analytics.models.config import SYSTEM_PROMPT, Settings, TargetConfig
from llm_reliability_analytics.runner.http_target import build_http_client
from llm_reliability_analytics.runner.llm_client import (
    DEFAULT_LOCAL_MODEL,
    BaseLLMClient,
    resolve_execution_mode,
)
from llm_reliability_analytics.runner.mock_client import MockLLMClient
from llm_reliability_analytics.runner.ollama_client import OllamaLLMClient
from llm_reliability_analytics.runner.openai_compatible_client import OpenAICompatibleClient, resolve_endpoint
from llm_reliability_analytics.runner.python_target import build_python_client
from llm_reliability_analytics.runner.recorder import RecordedClient, recorder_for

MockMode = Literal["deterministic", "semi_random"]


def build_llm_client(
    provider: str,
    run_mode: str,
    model_name: str | None,
    temperature: float = 0.0,
    max_output_tokens: int = 128,
    timeout_seconds: float = 30.0,
    mock_mode: MockMode = "deterministic",
    seed: int = 42,
    failure_rate: float = 0.0,
    top_p: float | None = None,
    target: TargetConfig | None = None,
    settings: Settings | None = None,
) -> BaseLLMClient:
    settings = settings or {}
    if provider == "http":
        if target is None or target.http is None:
            raise ValueError("provider http needs its configured target.")
        return _recorded(build_http_client(target, timeout_seconds, settings, temperature, max_output_tokens), target, timeout_seconds)

    if provider == "python":
        if target is None:
            raise ValueError("provider python needs its configured target.")
        options = {"temperature": temperature, "max_tokens": max_output_tokens, "top_p": top_p, "timeout": timeout_seconds, "settings": settings}
        return _recorded(build_python_client(target, options, timeout_seconds), target, timeout_seconds)

    execution_mode = resolve_execution_mode(provider=provider, mode=run_mode)

    if execution_mode == "real_api":
        stripped_model = (model_name or "").strip()
        if not stripped_model:
            raise ValueError("An OpenAI-compatible model name is required.")
        return OpenAICompatibleClient(
            model_name=stripped_model,
            temperature=temperature,
            max_output_tokens=max_output_tokens,
            timeout_seconds=timeout_seconds,
            top_p=top_p,
            system_prompt=str(settings.get(SYSTEM_PROMPT, "")),
            **({**resolve_endpoint(target), "extra_body": target.extra_body or {}} if target is not None else {}),
        )

    if execution_mode == "real_local":
        resolved_model = (model_name or "").strip() or DEFAULT_LOCAL_MODEL
        return OllamaLLMClient(
            model_name=resolved_model,
            temperature=temperature,
            max_output_tokens=max_output_tokens,
            timeout_seconds=timeout_seconds,
            top_p=top_p,
            system_prompt=str(settings.get(SYSTEM_PROMPT, "")),
        )

    if model_name == "mock-noisy":
        mock_mode = "semi_random"
    elif model_name == "mock-failing":
        mock_mode = "semi_random"
        failure_rate = 1.0

    # mock-baseline and other direct-run labels keep the caller's mock settings.
    return MockLLMClient(mode=mock_mode, seed=seed, failure_rate=failure_rate)


def _recorded(client: BaseLLMClient, target: TargetConfig, timeout_seconds: float) -> BaseLLMClient:
    if not (target.recorder_upstream or target.telemetry_wait):
        return client
    return RecordedClient(client, recorder_for(target.id), timeout_seconds, bool(target.recorder_upstream), target.telemetry_wait)
