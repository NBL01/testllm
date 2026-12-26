"""Read OTLP trace exports: LLM spans become draft test cases, tool and retriever spans the steps of an attempt."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from google.protobuf.json_format import MessageToDict
from google.protobuf.message import DecodeError
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
from pydantic import BaseModel

from llm_reliability_analytics.models.domain import OracleType, Provenance, TestCase, TestSource

OPERATIONS = {"chat", "text_completion", "generate_content"}
CONTENT_HINT = ("content capture is off by default; set OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT=span_only "
                "(Python instrumentors) or OTEL_INSTRUMENTATION_GENAI_CAPTURE_CONTENT=SPAN_ONLY (the specification's name)")


class SkippedSpan(BaseModel):
    ref: str
    reason: str


class TraceImport(BaseModel):
    cases: list[TestCase]
    skipped: list[SkippedSpan]
    duplicates: int
    other_spans: int


def _value(node: Any) -> Any:
    """Plain Python value of an OTLP AnyValue."""
    if not isinstance(node, dict):
        return None
    if "arrayValue" in node:
        return [_value(item) for item in node["arrayValue"].get("values", [])]
    if "kvlistValue" in node:
        return _attributes(node["kvlistValue"].get("values", []))
    return next(iter(node.values()), None)


def _attributes(pairs: list[dict[str, Any]]) -> dict[str, Any]:
    return {pair["key"]: _value(pair.get("value")) for pair in pairs}


def _documents(path: Path) -> list[Any]:
    text = path.read_text(encoding="utf-8")
    try:
        return [json.loads(text)]
    except json.JSONDecodeError:
        pass
    documents = []
    for number, line in enumerate(text.splitlines(), start=1):
        if line.strip():
            try:
                documents.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{number}: not JSON; expected an OTLP-JSON document or one per line") from exc
    return documents


def _spans(documents: list[Any]) -> Iterator[dict[str, Any]]:
    for document in documents:
        if not isinstance(document, dict) or "resourceSpans" not in document:
            raise ValueError("not an OTLP-JSON trace export: no top-level resourceSpans")
        for resource in document["resourceSpans"]:
            for scope in resource.get("scopeSpans", []):
                yield from scope.get("spans", [])


def read_export(body: bytes, content_type: str) -> dict[str, Any]:
    """One OTLP/HTTP trace export, JSON or protobuf, as an OTLP-JSON document."""
    if "json" in content_type:
        return json.loads(body)
    message = ExportTraceServiceRequest()
    try:
        message.ParseFromString(body)
    except DecodeError as exc:
        raise ValueError("not an OTLP protobuf trace export") from exc
    return {"resourceSpans": [], **MessageToDict(message)}


def read_steps(document: Any) -> tuple[int, list[tuple[int, dict[str, Any]]], list[Any] | None]:
    """Span count, executed tools with their start time, and retrieved documents, None without a retriever span."""
    count, tools, sources = 0, [], None
    for span in _spans([document]):
        count += 1
        attributes = _attributes(span.get("attributes", []))
        kind, operation = attributes.get("openinference.span.kind"), attributes.get("gen_ai.operation.name")
        if kind == "TOOL" or operation == "execute_tool":
            name = attributes.get("tool.name") or attributes.get("gen_ai.tool.name") or span.get("name")
            recorded = attributes.get("gen_ai.tool.call.arguments", attributes.get("input.value"))
            tools.append((int(span.get("startTimeUnixNano") or 0), {"name": str(name), **({} if recorded is None else {"args": _arguments(recorded)})}))
        elif kind == "RETRIEVER" or operation == "vector_db_retrieve":
            sources = (sources or []) + _retrieved(attributes)
    return count, tools, sources


def _json(value: Any) -> Any:
    try:
        return json.loads(value) if isinstance(value, str) else value
    except json.JSONDecodeError:
        return value


def _arguments(value: Any) -> dict[str, Any]:
    """A tool's arguments as an object: OpenLLMetry wraps them in `inputs`, and a single text argument has no name."""
    parsed = _json(value)
    if isinstance(parsed, dict):
        return parsed["inputs"] if "input_str" in parsed and isinstance(parsed.get("inputs"), dict) else parsed
    return {} if value in (None, "") else {"input": value}


def _retrieved(attributes: dict[str, Any]) -> list[Any]:
    """Documents of a retriever span: OpenInference lists them as attributes, OpenLLMetry inside the span's output."""
    documents: list[Any] = []
    while any(key.startswith(f"retrieval.documents.{len(documents)}.") for key in attributes):
        base = f"retrieval.documents.{len(documents)}.document."
        documents.append({name: _json(attributes[base + name]) if name == "metadata" else attributes[base + name]
                          for name in ("id", "content", "metadata") if attributes.get(base + name) is not None})
    if documents:
        return documents
    output = _json(attributes.get("gen_ai.task.output", attributes.get("output.value")))
    listed = output.get("documents") if isinstance(output, dict) else None
    return listed if isinstance(listed, list) else []


def _text(content: Any) -> str:
    """Text of a message: a string, a list of parts, or the JSON of either."""
    if isinstance(content, str):
        return content
    if isinstance(content, dict):
        return _text(content.get("content", content.get("text")))
    if isinstance(content, list):
        return "\n".join(filter(None, (_text(part) for part in content
                                       if not isinstance(part, dict) or part.get("type", "text") == "text")))
    return ""


def _decoded(value: Any) -> Any:
    """Decodes a JSON string only when it holds messages or parts; an answer that is itself JSON stays text."""
    if not isinstance(value, str) or value.lstrip()[:1] not in {"[", "{"}:
        return value
    try:
        decoded = json.loads(value)
    except json.JSONDecodeError:
        return value
    items = decoded if isinstance(decoded, list) else [decoded]
    is_messages = bool(items) and all(isinstance(item, dict) and item.keys() & {"messages", "parts", "content"} for item in items)
    return decoded if is_messages else value


def _messages(value: Any) -> list[tuple[str, str]]:
    value = _decoded(value)
    if isinstance(value, dict) and "messages" in value:
        value = value["messages"]
    items = value if isinstance(value, list) else [value]
    return [(str(item.get("role", "")), _text(item.get("parts", item.get("content")))) if isinstance(item, dict)
            else ("", _text(item)) for item in items]


def _indexed(attributes: dict[str, Any], prefix: str, infix: str = "") -> list[tuple[str, str]]:
    """Messages flattened as `<prefix>.<i>.<infix>role` and `<prefix>.<i>.<infix>content`."""
    messages = []
    while any(key.startswith(f"{prefix}.{len(messages)}.") for key in attributes):
        base = f"{prefix}.{len(messages)}.{infix}"
        content = _text(_decoded(attributes.get(f"{base}content")))
        parts = 0
        while (part := attributes.get(f"{base}contents.{parts}.message_content.text")) is not None:
            content = f"{content}\n{part}" if content else str(part)
            parts += 1
        messages.append((str(attributes.get(f"{base}role") or ""), content))
    return messages


def _first(*candidates: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """The first vocabulary that holds any text wins."""
    for messages in candidates:
        messages = [(role, text) for role, text in messages if text.strip()]
        if messages:
            return messages
    return []


def _prompt(attributes: dict[str, Any]) -> str:
    system = [("system", text) for _, text in _messages(attributes.get("gen_ai.system_instructions"))]
    genai = _messages(attributes.get("gen_ai.input.messages"))
    messages = _first(system + genai if any(text for _, text in genai) else [],
                      _indexed(attributes, "llm.input_messages", "message."), _indexed(attributes, "gen_ai.prompt"),
                      _messages(attributes.get("gen_ai.prompt")), _messages(attributes.get("input.value")))
    if len(messages) == 1:
        return messages[0][1]
    # Ponytail: a conversation becomes one labelled text; upgrade to a `messages` field on the case when the runner can send one.
    return "\n\n".join(f"{(role or 'user').capitalize()}: {text}" for role, text in messages)


def _answer(attributes: dict[str, Any]) -> str:
    messages = _first(_messages(attributes.get("gen_ai.output.messages")),
                      _indexed(attributes, "llm.output_messages", "message."), _indexed(attributes, "gen_ai.completion"),
                      _messages(attributes.get("gen_ai.completion")), _messages(attributes.get("output.value")))
    return messages[0][1] if messages else ""


def _is_llm_span(span: dict[str, Any], attributes: dict[str, Any]) -> bool:
    return (attributes.get("gen_ai.operation.name") in OPERATIONS or attributes.get("openinference.span.kind") == "LLM"
            or span.get("name") == "llm_request" or any(key.startswith("gen_ai.prompt") for key in attributes))


def import_traces(path: str | Path, dataset_version: str = "traces-0.01") -> TraceImport:
    """Every LLM span with a prompt and a text answer becomes a draft case; the observed answer still needs approval."""
    result = TraceImport(cases=[], skipped=[], duplicates=0, other_spans=0)
    seen: set[tuple[str, str]] = set()
    try:
        for span in _spans(_documents(Path(path))):
            attributes: dict[str, Any] = {}
            for event in span.get("events", []):  # older instrumentors record content on span events
                attributes.update(_attributes(event.get("attributes", [])))
            attributes.update(_attributes(span.get("attributes", [])))
            if not _is_llm_span(span, attributes):
                result.other_spans += 1
                continue
            ref = f"{span.get('traceId', '')}/{span.get('spanId', '')}"
            prompt, answer = _prompt(attributes), _answer(attributes)
            if not prompt or not answer:
                missing = "no prompt or answer text" if not prompt and not answer else "no prompt text" if not prompt else "no answer text"
                result.skipped.append(SkippedSpan(ref=ref, reason=missing if prompt else f"{missing}; {CONTENT_HINT}"))
            elif (prompt, answer) in seen:
                result.duplicates += 1
            else:
                seen.add((prompt, answer))
                model = attributes.get("gen_ai.response.model") or attributes.get("gen_ai.request.model") or attributes.get("llm.model_name")
                result.cases.append(TestCase(
                    id=f"trace-{ref.replace('/', '-')}", test_source=TestSource.TRACE_REPLAY, dataset_version=dataset_version,
                    category="trace", difficulty="medium", prompt=prompt, expected_answer=answer,
                    oracle_type=OracleType.EXACT_MATCH, status="draft",
                    provenance=Provenance(kind="trace", ref=ref, model=str(model) if model else None)))
    except (AttributeError, KeyError, TypeError) as exc:
        raise ValueError(f"{path}: malformed OTLP-JSON span data ({type(exc).__name__}: {exc})") from exc
    return result
