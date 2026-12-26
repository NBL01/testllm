"""Live telemetry: a system's own OpenTelemetry export tells which tools ran and which sources were used."""

import gzip
import json
import socket
import threading
import time

import httpx
import pytest
from google.protobuf.json_format import ParseDict
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest

from llm_reliability_analytics.cli.llmrel import main
from llm_reliability_analytics.ingestion.config_loader import ConfigError, load_config
from llm_reliability_analytics.ingestion.otlp_json import read_export, read_steps
from llm_reliability_analytics.models.domain import TestCase as DomainTestCase
from llm_reliability_analytics.oracles.steps import evaluate_steps
from llm_reliability_analytics.runner import recorder as recorder_module
from llm_reliability_analytics.runner.llm_client import BaseLLMClient, LLMGeneration
from llm_reliability_analytics.runner.recorder import RecordedClient, Recorder, Recording, recorder_for, recorder_server
from llm_reliability_analytics.runner.test_runner import TestRunner as BatchRunner
from support import everything_stored, isolated, use_config  # noqa: F401 - isolated is an autouse fixture

PROTOBUF = {"content-type": "application/x-protobuf"}
REFUND = "Annual plans are eligible for a full refund within 30 days of purchase."
# Attribute sets as openinference-instrumentation-langchain 0.1.94 and opentelemetry-instrumentation-langchain 0.64.2 export them.
OI_TOOL = {"openinference.span.kind": "TOOL", "tool.name": "convert", "input.value": '{"amount": 5, "currency": "KZT"}', "output.value": "5.0 KZT"}
OI_TEXT_TOOL = {"openinference.span.kind": "TOOL", "tool.name": "calculator", "input.value": "17 * 23"}
OI_RETRIEVER = {"openinference.span.kind": "RETRIEVER", "input.value": "refund policy",
                "retrieval.documents.0.document.content": REFUND, "retrieval.documents.0.document.metadata": '{"source": "refund-policy.md"}'}
OI_LLM = {"openinference.span.kind": "LLM", "llm.output_messages.0.message.tool_calls.0.tool_call.function.name": "calculator"}
LLMETRY_TOOL = {"traceloop.span.kind": "tool", "gen_ai.operation.name": "execute_tool", "gen_ai.tool.name": "convert",
                "gen_ai.tool.call.arguments": json.dumps({"input_str": "{'amount': 5, 'currency': 'KZT'}", "tags": [], "metadata": {},
                                                          "inputs": {"amount": 5, "currency": "KZT"}, "kwargs": {"name": None}})}
LLMETRY_RETRIEVER = {"traceloop.span.kind": "task", "gen_ai.operation.name": "vector_db_retrieve",
                     "gen_ai.task.output": json.dumps({"documents": [{"page_content": REFUND, "metadata": {"source": "refund-policy.md"}}]})}
CONVERT = {"name": "convert", "args": {"amount": 5, "currency": "KZT"}}


def document(*spans: dict, first_start: int = 100) -> dict:
    """An OTLP-JSON export; later spans start earlier, as in a batch ordered by end time."""
    return {"resourceSpans": [{"scopeSpans": [{"spans": [
        {"name": "span", "startTimeUnixNano": str(first_start - index),
         "attributes": [{"key": key, "value": {"stringValue": value}} for key, value in attributes.items()]}
        for index, attributes in enumerate(spans)]}]}]}


def protobuf(*spans: dict, first_start: int = 100) -> bytes:
    return ParseDict(document(*spans, first_start=first_start), ExportTraceServiceRequest()).SerializeToString()


def steps(*spans: dict) -> tuple[int, list, list | None]:
    count, tools, sources = read_steps(read_export(protobuf(*spans), PROTOBUF["content-type"]))
    return count, [call for _, call in sorted(tools, key=lambda tool: tool[0])], sources


def test_tools_and_sources_are_read_from_both_vocabularies_of_a_binary_export():
    assert steps(OI_LLM, OI_TOOL, OI_TEXT_TOOL) == (3, [{"name": "calculator", "args": {"input": "17 * 23"}}, CONVERT], None)
    assert steps(LLMETRY_TOOL) == (1, [CONVERT], None)
    for retriever in (OI_RETRIEVER, LLMETRY_RETRIEVER):
        count, tools, sources = steps(retriever)
        assert (count, tools, len(sources)) == (1, [], 1)
        assert evaluate_steps({"sources_required": ["refund-policy.md"], "sources_forbidden": ["pricing.md"]}, [], sources).is_correct
    assert read_steps(read_export(json.dumps(document(OI_TOOL)).encode(), "application/json"))[1] == [(100, CONVERT)]
    assert read_export(b"", PROTOBUF["content-type"]) == {"resourceSpans": []}
    with pytest.raises(ValueError):
        read_export(b"\xff\xff not protobuf", PROTOBUF["content-type"])


def test_telemetry_fills_only_what_is_unknown_and_nothing_when_it_did_not_arrive_or_was_unreadable():
    def applied(recording: Recording, **reported):
        generation = LLMGeneration(text="x", **reported)
        recording.apply_telemetry(generation)
        recording.apply(generation)
        return generation.tool_calls, generation.contexts, generation.metadata["telemetry"]
    arrived = Recording(spans=2, executed=[(2, {"name": "b", "args": {}}), (1, CONVERT)], sources=["doc"], model_calls=1, tool_calls=[{"name": "asked", "args": {}}])
    assert applied(arrived) == ([CONVERT, {"name": "b", "args": {}}], ["doc"], {"spans": 2})
    assert applied(arrived, tool_calls=["own"], contexts=["mine"])[:2] == (["own"], ["mine"])
    assert applied(Recording(spans=3)) == ([], None, {"spans": 3})
    assert applied(Recording(spans=3, sources=[]))[1] == []  # a search that found nothing is known
    assert applied(Recording()) == (None, None, {"spans": 0, "problem": "no telemetry arrived"})
    unreadable = Recording(spans=2, executed=[(1, CONVERT)], telemetry_problem="a telemetry batch could not be read", model_calls=1)
    assert applied(unreadable)[:2] == ([], None)  # the recorder still answers for the tools


def test_a_tool_span_without_arguments_takes_them_from_the_recorded_request():
    bare = {"gen_ai.operation.name": "execute_tool", "gen_ai.tool.name": "convert"}
    assert steps(bare) == (1, [{"name": "convert"}], None)
    first, second = {"name": "convert", "args": {"amount": 1}}, {"name": "convert", "args": {"amount": 2}}
    for asked, expected in (([first, second], [first, second]), ([], [{"name": "convert", "args": {}}] * 2)):
        recording, generation = Recording(tool_calls=list(asked), spans=2, executed=[(1, {"name": "convert"}), (2, {"name": "convert"})]), LLMGeneration(text="x")
        recording.apply_telemetry(generation)
        assert generation.tool_calls == expected and recording.tool_calls == asked


def test_the_wait_ends_with_a_batch_sent_after_the_answer_and_is_not_counted_as_latency():
    recorder = Recorder()
    with recorder.attempt(1) as recording:
        recorder.telemetry(time.monotonic(), (1, [], []))
        assert recorder.await_telemetry(recording, 0.05) >= 0.05  # sent before the answer: more may follow
        threading.Timer(0.05, lambda: recorder.telemetry(time.monotonic(), (1, [], []))).start()
        assert recorder.await_telemetry(recording, 5) < 2

    class Agent(BaseLLMClient):
        def generate(self, prompt: str) -> str:
            threading.Timer(0.3, lambda: recorder.telemetry(time.monotonic(), (4, [(1, CONVERT)], []))).start()
            return "done"
    start = time.perf_counter()
    [result] = BatchRunner(RecordedClient(Agent(), recorder, 5, through_recorder=False, telemetry_wait=5)).run([case()])
    assert 0.3 <= time.perf_counter() - start < 3 and result.latency_ms < 250
    reported = json.loads(result.target_result_json)
    assert reported["tool_calls"] == [CONVERT] and reported["metadata"] == {"telemetry": {"spans": 4}}
    [silent] = BatchRunner(RecordedClient(Agent(), Recorder(), 5, through_recorder=False, telemetry_wait=0.05)).run([case()])
    assert json.loads(silent.target_result_json or "{}").get("tool_calls") is None


def case() -> DomainTestCase:
    return DomainTestCase(id="c", category="x", difficulty="easy", prompt="p", expected_answer="done", oracle_type="exact_match")


AGENT = '''
import threading
import httpx

def send(name):
    reply = httpx.post("http://127.0.0.1:{port}/telemetry/agent/v1/traces", content=open(r"{folder}/" + name, "rb").read(),
                       headers={{"content-type": "application/x-protobuf"}})
    assert (reply.status_code, reply.content) == (200, b"")

def answer(prompt, options):
    send("during.bin")
    threading.Timer(0.2, send, ["after.bin"]).start()
    return "290"
'''


@pytest.fixture
def system(tmp_path, monkeypatch):
    """A client's agent whose only change is where its OpenTelemetry export goes."""
    monkeypatch.setattr(recorder_module, "_recorders", {})
    with socket.create_server(("127.0.0.1", 0)) as unused:
        port = unused.getsockname()[1]
    module = f"traced_{tmp_path.name.replace('-', '_')}"
    (tmp_path / f"{module}.py").write_text(AGENT.format(port=port, folder=tmp_path))
    (tmp_path / "during.bin").write_bytes(protobuf(OI_LLM, OI_TEXT_TOOL, first_start=200))
    (tmp_path / "after.bin").write_bytes(protobuf(OI_TOOL, OI_RETRIEVER, first_start=100))
    rules = {"tools_required": [CONVERT, {"name": "calculator", "args": {"input": "17 * 23"}}], "tools_in_order": True,
             "tools_forbidden": ["refund"], "sources_required": ["refund-policy.md"]}
    (tmp_path / "cases.jsonl").write_text(json.dumps({"id": "price", "category": "x", "difficulty": "easy", "prompt": "Price?",
                                                      "expected_answer": "290", "oracle_type": "exact_match", "metadata": rules}))
    config = tmp_path / "llmrel.yaml"
    config.write_text(json.dumps({
        "version": 1, "defaults": {"repeat_count": 2}, "datasets": [{"id": "d", "path": "cases.jsonl"}],
        "targets": [{"id": "agent", "provider": "python", "model": "agent", "python": {"callable": f"{module}:answer"}, "telemetry_wait": 5}]}))
    use_config(monkeypatch, config)
    return config, port


def test_a_ci_run_grades_tools_and_sources_from_the_export_of_an_unchanged_system(system, tmp_path):
    config, port = system
    out = tmp_path / "run.json"
    assert main(["run", "--config", str(config), "--out", str(out), "--min-pass-rate", "1", "--recorder-port", str(port)]) == 0
    stored = everything_stored(tmp_path / "llmrel.duckdb")
    assert '"telemetry": {"spans": 4}' in stored and '"recorder"' not in stored and "refund-policy.md" in stored


def test_the_receiver_takes_json_and_gzip_and_refuses_unknown_targets_and_unreadable_exports(system):
    config, port = system
    url = f"http://127.0.0.1:{port}/telemetry/agent/v1/traces"
    with recorder_server("127.0.0.1", port), recorder_for("agent").attempt(1) as recording:
        assert httpx.post(url.replace("agent", "other"), content=protobuf(OI_TOOL), headers=PROTOBUF).status_code == 404
        packed = httpx.post(url, content=gzip.compress(protobuf(OI_TOOL)), headers={**PROTOBUF, "content-encoding": "gzip"})
        as_json = httpx.post(url, json=document(OI_TEXT_TOOL))
        assert (packed.status_code, as_json.status_code, as_json.json()) == (200, 200, {})
        assert (recording.spans, len(recording.executed), recording.telemetry_problem) == (2, 2, None)
        assert httpx.post(url, content=b"\xff\xff not an export", headers=PROTOBUF).status_code == 400
        assert recording.telemetry_problem == "a telemetry batch could not be read"


def test_the_setting_is_refused_where_there_is_no_system_to_report(system):
    config, _ = system
    data = json.loads(config.read_text())
    data["targets"] = [{"id": "m", "provider": "mock", "model": "mock-baseline", "telemetry_wait": 5}]
    config.write_text(json.dumps(data))
    with pytest.raises(ConfigError, match="telemetry_wait is only valid for providers http and python"):
        load_config(config)
