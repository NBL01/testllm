"""OTLP-JSON import: each attribute vocabulary becomes draft cases, and drafts stay out of jobs until approved."""

import json

import pytest

from llm_reliability_analytics.cli.llmrel import main
from llm_reliability_analytics.ingestion.otlp_json import import_traces
from llm_reliability_analytics.storage.evaluation_job_repository import EvaluationJobCreate
from llm_reliability_analytics.workflow.evaluation_jobs import EmptyDatasetError, create_job


def any_value(value):
    if isinstance(value, list):
        return {"arrayValue": {"values": [any_value(item) for item in value]}}
    if isinstance(value, dict):
        return {"kvlistValue": {"values": pairs(value)}}
    return {"stringValue": value}


def pairs(attributes: dict) -> list[dict]:
    return [{"key": key, "value": any_value(value)} for key, value in attributes.items()]


def span(span_id: str, attributes: dict, name: str = "chat m", events: list[dict] | None = None) -> dict:
    return {"traceId": "t1", "spanId": span_id, "name": name, "attributes": pairs(attributes),
            "events": [{"name": "content", "attributes": pairs(item)} for item in events or []]}


def export(*spans: dict) -> dict:
    return {"resourceSpans": [{"scopeSpans": [{"spans": list(spans)}]}]}


CHAT = {"gen_ai.operation.name": "chat", "gen_ai.request.model": "asked", "gen_ai.response.model": "served"}
IN = [{"role": "user", "parts": [{"type": "text", "content": "Capital of France?"}]}]
OUT = [{"role": "assistant", "parts": [{"type": "tool_call", "name": "x"}, {"type": "text", "content": "Paris"}]}]
SPANS = {
    "genai-structured": span("s", {**CHAT, "gen_ai.input.messages": IN, "gen_ai.output.messages": OUT}),
    "genai-json-string": span("s", {**CHAT, "gen_ai.input.messages": json.dumps(IN), "gen_ai.output.messages": json.dumps(OUT)}),
    "genai-old-indexed": span("s", {"gen_ai.response.model": "served", "gen_ai.prompt.0.role": "user", "gen_ai.prompt.0.content": "Capital of France?",
                                    "gen_ai.completion.0.content": "Paris"}),
    "genai-old-events": span("s", CHAT, events=[{"gen_ai.prompt": "Capital of France?"}, {"gen_ai.completion": "Paris"}]),
    "openinference": span("s", {"openinference.span.kind": "LLM", "llm.model_name": "served", "input.value": '{"messages": []}',
                                "llm.input_messages.0.message.role": "user", "llm.input_messages.0.message.content": "Capital of France?",
                                "llm.output_messages.0.message.contents.0.message_content.text": "Paris"}),
    "openinference-values": span("s", {"openinference.span.kind": "LLM", "llm.model_name": "served",
                                       "input.value": '{"messages": [{"role": "user", "content": "Capital of France?"}]}', "output.value": "Paris"}),
}


@pytest.mark.parametrize("name", SPANS)
def test_each_vocabulary_becomes_the_same_draft_case(tmp_path, name):
    path = tmp_path / "trace.json"
    path.write_text(json.dumps(export(SPANS[name])))
    [case] = import_traces(path).cases
    assert (case.id, case.prompt, case.expected_answer, case.status) == ("trace-t1-s", "Capital of France?", "Paris", "draft")
    assert case.provenance.model_dump() == {"kind": "trace", "ref": "t1/s", "model": "served"}


def test_system_instructions_and_turns_are_labelled(tmp_path):
    path = tmp_path / "trace.json"
    path.write_text(json.dumps(export(span("s", {**CHAT, "gen_ai.system_instructions": [{"type": "text", "content": "Be brief."}],
                                                 "gen_ai.input.messages": IN, "gen_ai.output.messages": OUT}))))
    assert import_traces(path).cases[0].prompt == "System: Be brief.\n\nUser: Capital of France?"


@pytest.mark.parametrize("attributes", [
    {"openinference.span.kind": "LLM", "input.value": "q", "output.value": '{"city": "Paris"}'},
    {"gen_ai.prompt.0.content": "q", "gen_ai.completion.0.content": '{"city": "Paris"}'},
    {**CHAT, "gen_ai.input.messages": [{"role": "user", "parts": [{"type": "text", "content": "q"}]}],
     "gen_ai.output.messages": [{"role": "assistant", "parts": [{"type": "text", "content": '{"city": "Paris"}'}]}]}])
def test_an_answer_that_is_json_stays_text(tmp_path, attributes):
    path = tmp_path / "trace.json"
    path.write_text(json.dumps(export(span("s", attributes))))
    assert import_traces(path).cases[0].expected_answer == '{"city": "Paris"}'


def test_collector_jsonl_counts_what_it_leaves_out(tmp_path):
    path = tmp_path / "traces.jsonl"
    good = SPANS["genai-structured"]
    lines = [export(good, span("db", {"db.system": "postgres"}, name="SELECT")), export({**good, "spanId": "again"}),
             export(span("empty", {}, name="llm_request"), span("tool", {**CHAT, "gen_ai.input.messages": IN}))]
    path.write_text("\n".join(json.dumps(line) for line in lines))
    result = import_traces(path)
    assert (len(result.cases), result.duplicates, result.other_spans) == (1, 1, 1)
    empty, tool = result.skipped
    assert empty.ref == "t1/empty" and "OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT" in empty.reason
    assert tool.reason == "no answer text"


@pytest.mark.parametrize("text, message", [
    ('{"spans": []}', "no top-level resourceSpans"), ("{}\nnot json", ":2: not JSON"), ('{"resourceSpans": [3]}', "malformed")])
def test_other_files_are_refused(tmp_path, text, message):
    path = tmp_path / "x.json"
    path.write_text(text)
    with pytest.raises(ValueError, match=message):
        import_traces(path)


def test_cli_writes_drafts_that_a_job_takes_only_after_approval(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(tmp_path / "t.duckdb"))
    source, out = tmp_path / "trace.json", tmp_path / "drafts.jsonl"
    source.write_text(json.dumps(export(SPANS["genai-structured"])))
    assert main(["import-traces", str(source), "--out", str(out)]) == 0
    assert "1 draft case" in capsys.readouterr().out
    with pytest.raises(EmptyDatasetError):
        create_job(EvaluationJobCreate(input_path=str(out)))
    # Drafts may already be reviewed by hand, so a second import never overwrites them.
    assert main(["import-traces", str(source), "--out", str(out)]) == 4
    out.write_text(out.read_text().replace('"draft"', '"approved"'))
    assert create_job(EvaluationJobCreate(input_path=str(out))).dataset_snapshot[0]["provenance"]["ref"] == "t1/s"

    source.write_text(json.dumps(export(span("empty", CHAT))))
    assert main(["import-traces", str(source), "--out", str(tmp_path / "none.jsonl")]) == 5
    assert not (tmp_path / "none.jsonl").exists()
    assert main(["import-traces", str(tmp_path / "absent.json"), "--out", str(tmp_path / "none.jsonl")]) == 4
