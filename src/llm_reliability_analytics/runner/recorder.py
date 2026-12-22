"""The recorder: a client's system calls its model through this address, so the tool calls of each attempt are known."""

from __future__ import annotations

import json
import os
import socket
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

import httpx
import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, StreamingResponse
from starlette.routing import Mount, Route
from starlette.types import Receive, Scope, Send

from llm_reliability_analytics.ingestion.config_loader import loaded_config
from llm_reliability_analytics.runner.llm_client import BaseLLMClient, LLMGeneration, LLMServiceUnavailableError

CHAT_PATHS = ("/api/chat", "/chat/completions", "/responses")
MAX_RECORDED_BYTES = 10_000_000
_HOP_HEADERS = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailer", "transfer-encoding", "upgrade"}


class RecorderAddressError(ValueError):
    """The recorder address is already in use or not allowed."""


@dataclass
class Recording:
    """What one attempt asked its model for; unreadable when any chat reply could not be read."""

    model_calls: int = 0
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    problem: str | None = None

    def add(self, body: bytes) -> None:
        self.model_calls += 1
        try:
            self.tool_calls += read_tool_calls(body.decode())
        except (ValueError, TypeError, AttributeError, KeyError, RecursionError):
            self.problem = "a model reply could not be read"

    def apply(self, generation: LLMGeneration) -> None:
        """Steps the target reports itself win; no recorded model call is not the same as no tool call."""
        generation.metadata = {**generation.metadata, "recorder": {
            "model_calls": self.model_calls, **({"problem": self.problem} if self.problem else {})}}
        if generation.tool_calls is None and self.model_calls and not self.problem:
            generation.tool_calls = self.tool_calls


class Recorder:
    """Model traffic of one target; one attempt records at a time, so what arrives during it belongs to it."""

    def __init__(self) -> None:
        self._turn = threading.Lock()
        self._changed = threading.Condition()
        self._current: Recording | None = None
        self._open = 0

    @contextmanager
    def attempt(self, timeout: float) -> Iterator[Recording]:
        if not self._turn.acquire(timeout=timeout):
            raise LLMServiceUnavailableError("the recorder is still busy with another attempt of this target")
        try:
            recording = Recording()
            with self._changed:
                # Ponytail: a timed-out agent that is between two model calls is not seen here; upgrade to a run id in the model address.
                if not self._changed.wait_for(lambda: self._open == 0, timeout):
                    recording.problem = "an earlier attempt was still calling the model"
                self._current = recording
            try:
                yield recording
            finally:
                with self._changed:
                    self._current = None
        finally:
            self._turn.release()

    def opened(self) -> Recording | None:
        with self._changed:
            self._open += 1
            return self._current

    def closed(self, recording: Recording | None, body: bytes | None) -> None:
        with self._changed:
            self._open -= 1
            if recording is not None and body is not None:
                recording.add(body)
            self._changed.notify_all()


_recorders: dict[str, Recorder] = {}


def recorder_for(target_id: str) -> Recorder:
    return _recorders.setdefault(target_id, Recorder())


@dataclass
class RecordedClient(BaseLLMClient):
    """A target client whose attempts are recorded."""

    inner: BaseLLMClient
    recorder: Recorder
    timeout_seconds: float

    def generate(self, prompt: str) -> str:
        return self.generate_with_metadata(prompt).text

    def generate_with_metadata(self, prompt: str, seed: int | None = None) -> LLMGeneration:
        with self.recorder.attempt(self.timeout_seconds) as recording:
            try:
                generation = self.inner.generate_with_metadata(prompt, seed=seed)
            except Exception as exc:
                if (partial := getattr(exc, "generation", None)) is not None:
                    recording.apply(partial)
                raise
        recording.apply(generation)
        return generation


def read_tool_calls(text: str) -> list[dict[str, Any]]:
    """Tool calls in a chat reply: Ollama, OpenAI chat completions or OpenAI responses, whole or streamed."""
    calls: list[dict[str, Any]] = []
    pieces: dict[tuple[int, int], dict[str, str]] = {}
    for document in _documents(text):
        calls += [_function(call) for call in (document.get("message") or {}).get("tool_calls") or []]
        for choice in document.get("choices") or []:
            calls += [_function(call) for call in (choice.get("message") or {}).get("tool_calls") or []]
            for position, piece in enumerate((choice.get("delta") or {}).get("tool_calls") or []):
                whole = pieces.setdefault((choice.get("index", 0), piece.get("index", position)), {"name": "", "arguments": ""})
                part = piece.get("function") or {}
                whole["name"] = whole["name"] or part.get("name") or ""
                whole["arguments"] += part.get("arguments") or ""
        items = document.get("output") or ([document["item"]] if document.get("type") == "response.output_item.done" else [])
        calls += [_function({"function": item}) for item in items if item.get("type") in {"function_call", "mcp_call"}]
    return calls + [_function({"function": whole}) for whole in pieces.values()]


def _documents(text: str) -> list[dict[str, Any]]:
    try:
        return [json.loads(text)]
    except json.JSONDecodeError:
        lines = [line.strip() for line in text.splitlines()]
    if any(line.startswith("data:") for line in lines):
        lines = [line.removeprefix("data:").strip() for line in lines if line.startswith("data:")]
    return [json.loads(line) for line in lines if line and line != "[DONE]"]


def _function(call: dict[str, Any]) -> dict[str, Any]:
    arguments = call["function"].get("arguments")
    return {"name": call["function"]["name"], "args": json.loads(arguments or "{}") if isinstance(arguments, str) else arguments or {}}


class _Forward:
    """Passes a request to the target's configured model server unchanged; keys pass through and are never kept."""

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        request = Request(scope, receive)
        target_id, path = request.path_params["target_id"], request.path_params["path"]
        config = loaded_config()
        upstream = next((target.recorder_upstream for target in (config.targets if config else []) if target.id == target_id), None)
        if upstream is None:
            await JSONResponse({"error": f"no recorder for target '{target_id}'; set recorder_upstream in the config"}, 404)(scope, receive, send)
            return
        content = await request.body()
        headers = [(name, value) for name, value in request.headers.items()
                   if name not in _HOP_HEADERS | {"host", "content-length", "accept-encoding"}]
        url = f"{upstream.rstrip('/')}/{path}" + (f"?{request.url.query}" if request.url.query else "")
        recorder = recorder_for(target_id)
        recording, kept, read = recorder.opened(), bytearray(), False
        try:
            # No read timeout: how long a model may take is the client's decision.
            async with httpx.AsyncClient(timeout=httpx.Timeout(None, connect=10)) as client:
                async with client.stream(request.method, url, content=content, headers=[*headers, ("accept-encoding", "identity")]) as reply:
                    read = reply.is_success and f"/{path}".endswith(CHAT_PATHS)

                    async def body():
                        async for chunk in reply.aiter_raw():
                            if read and len(kept) <= MAX_RECORDED_BYTES:
                                kept.extend(chunk)
                            yield chunk

                    response = StreamingResponse(body(), reply.status_code)
                    response.raw_headers = [(name.lower(), value) for name, value in reply.headers.raw
                                            if name.decode("latin-1").lower() not in _HOP_HEADERS]
                    await response(scope, receive, send)
        except (httpx.ConnectError, httpx.ConnectTimeout):
            await JSONResponse({"error": f"the recorder cannot reach the model server of target '{target_id}'"}, 502)(scope, receive, send)
        finally:
            recorder.closed(recording, bytes(kept) if read else None)


recorder_app = Starlette(routes=[Route("/{target_id}/{path:path}", _Forward())])


@contextmanager
def recorder_server(host: str, port: int) -> Iterator[None]:
    """The recorder at the address `llmrel serve` gives it, for a run without the server."""
    try:
        listener = socket.create_server((host, port))
    except OSError as exc:
        raise RecorderAddressError(f"the recorder cannot listen on {host}:{port} ({os.strerror(exc.errno)}); stop `llmrel serve` or pass --recorder-port") from exc
    server = uvicorn.Server(uvicorn.Config(Starlette(routes=[Mount("/recorder", recorder_app)]), log_level="warning"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, name="recorder", daemon=True)
    thread.start()
    try:
        yield
    finally:
        server.should_exit = True
        thread.join(5)
        listener.close()
