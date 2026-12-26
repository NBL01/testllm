"""The `python` target: a function named in the config, called in this process, behind the normalized result."""

from __future__ import annotations

import copy
import importlib
import json
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

from llm_reliability_analytics.models.config import TargetConfig
from llm_reliability_analytics.runner.http_target import _array, _Mismatch, _output
from llm_reliability_analytics.runner.llm_client import (
    BaseLLMClient,
    LLMClientError,
    LLMConnectionError,
    LLMGeneration,
    LLMRequestError,
    LLMServiceUnavailableError,
)


def build_python_client(target: TargetConfig, options: dict[str, Any] | None = None, timeout_seconds: float = 30.0) -> PythonTargetClient:
    """Imports the function now, so a wrong name fails before any call."""
    if target.python is None:
        raise ValueError(f"targets.{target.id}.python: required for provider python")
    where = f"targets.{target.id}.python.callable: {target.python.callable}"
    module_name, function_name = target.python.callable.split(":")
    # Ponytail: one shared import path, so two targets need distinct module names; upgrade to a subprocess per target.
    if target.python.path not in sys.path:
        sys.path.append(target.python.path)
    importlib.invalidate_caches()
    try:
        function = getattr(importlib.import_module(module_name), function_name, None)
    except (Exception, SystemExit) as exc:  # noqa: BLE001 - client code can raise anything on import
        raise ValueError(f"{where}: import failed ({type(exc).__name__}: {exc}); searched {target.python.path} and the installed packages") from exc
    if not callable(function):
        raise ValueError(f"{where}: module {module_name} has no function {function_name}")
    return PythonTargetClient(target_id=target.id, model_name=target.model, function=function,
                              options={"model": target.model, **(options or {})}, timeout_seconds=timeout_seconds)


@dataclass
class PythonTargetClient(BaseLLMClient):
    """Calls `function(prompt, options)`; it returns text, or a dict with output and optional contexts and tool_calls."""

    target_id: str
    model_name: str
    function: Callable[[str, dict[str, Any]], Any] = field(repr=False)
    options: dict[str, Any]
    timeout_seconds: float

    def generate(self, prompt: str) -> str:
        return self.generate_with_metadata(prompt).text

    def _error(self, error_class: type[LLMClientError], text: str, raw: str | None = None) -> LLMClientError:
        error = error_class(f"python target '{self.target_id}': {text}")
        error.generation = LLMGeneration(text="", raw=raw)
        return error

    def _call(self, prompt: str, seed: int | None) -> Any:
        outcome: dict[str, Any] = {}

        def work() -> None:
            try:
                outcome["value"] = self.function(prompt, {**copy.deepcopy(self.options), "seed": seed, "session_id": str(uuid4())})
            except (Exception, SystemExit) as exc:  # noqa: BLE001 - reported to the caller below
                outcome["error"] = exc

        # Ponytail: Python cannot stop a thread, so a timed-out call keeps running unattended; upgrade to a subprocess per target.
        thread = threading.Thread(target=work, name=f"target-{self.target_id}", daemon=True)
        thread.start()
        thread.join(self.timeout_seconds)
        if thread.is_alive():
            raise self._error(LLMServiceUnavailableError, f"timed out after {self.timeout_seconds:g} s")
        if "error" in outcome:
            exc = outcome["error"]
            error_class = LLMConnectionError if isinstance(exc, ConnectionError) else LLMRequestError
            raise self._error(error_class, f"the function raised {type(exc).__name__}: {exc}") from exc
        return outcome["value"]

    def generate_with_metadata(self, prompt: str, seed: int | None = None) -> LLMGeneration:
        value = self._call(prompt, seed)
        try:
            raw = json.dumps({"output": value} if isinstance(value, str) else value, ensure_ascii=False)
        except (TypeError, ValueError, RecursionError) as exc:
            raise self._error(LLMRequestError, f"the function returned a value that is not JSON ({exc})") from None
        document = json.loads(raw)
        try:
            return LLMGeneration(text=_output(document, "output"), raw=raw, contexts=_array(document, "contexts", "contexts"),
                                 tool_calls=_array(document, "tool_calls", "tool_calls"))
        except _Mismatch as exc:
            raise self._error(LLMRequestError, str(exc), raw) from None
