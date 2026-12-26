"""The recorder: replies pass through unchanged, tool calls are read from every shape, and attempts never mix."""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

from llm_reliability_analytics.cli.llmrel import main
from llm_reliability_analytics.ingestion.config_loader import ConfigError, load_config
from llm_reliability_analytics.runner import recorder as recorder_module
from llm_reliability_analytics.runner.llm_client import LLMGeneration
from llm_reliability_analytics.runner.recorder import Recorder, Recording, read_tool_calls, recorder_server
from support import everything_stored, isolated, use_config  # noqa: F401 - isolated is an autouse fixture

CALL = {"name": "lookup", "args": {"key": "pro"}}
FUNCTION = {"name": "lookup", "arguments": '{"key": "pro"}'}


def sse(*documents) -> str:
    return "".join(f"event: x\ndata: {json.dumps(item)}\n\n" for item in documents) + "data: [DONE]\n\n"


def delta(*pieces) -> dict:
    return {"choices": [{"index": 0, "delta": {"tool_calls": list(pieces)}}]}


@pytest.mark.parametrize(("reply", "calls"), [
    (json.dumps({"message": {"content": "hi"}}), []),
    (json.dumps({"message": {"tool_calls": [{"function": {"name": "lookup", "arguments": {"key": "pro"}}}]}}), [CALL]),
    ('{"message": {"tool_calls": [{"function": {"name": "lookup", "arguments": {"key": "pro"}}}]}}\n{"message": {"content": ""}, "done": true}\n', [CALL]),
    (json.dumps({"choices": [{"message": {"content": None, "tool_calls": [{"id": "1", "function": FUNCTION}]}}]}), [CALL]),
    (sse(delta({"index": 0, "function": {"name": "lookup", "arguments": ""}}), delta({"index": 0, "function": {"arguments": '{"key":'}}),
         delta({"index": 1, "function": {"name": "pay", "arguments": ""}}), delta({"index": 0, "function": {"arguments": ' "pro"}'}}),
         {"choices": [], "usage": {}}), [CALL, {"name": "pay", "args": {}}]),
    (json.dumps({"output": [{"type": "reasoning"}, {"type": "function_call", **FUNCTION}]}), [CALL]),
    (sse({"type": "response.output_item.done", "item": {"type": "function_call", **FUNCTION}},
         {"type": "response.completed", "response": {"output": [{"type": "function_call", **FUNCTION}]}}), [CALL]),
])
def test_tool_calls_are_read_from_every_reply_shape(reply, calls):
    assert read_tool_calls(reply) == calls


def test_steps_are_left_unknown_when_nothing_or_something_unreadable_was_recorded():
    def applied(*bodies: bytes, reported=None):
        recording, generation = Recording(), LLMGeneration(text="x", tool_calls=reported)
        for body in bodies:
            recording.add(body)
        recording.apply(generation)
        return generation.tool_calls
    good = json.dumps({"message": {"tool_calls": [{"function": {"name": "lookup", "arguments": {"key": "pro"}}}]}}).encode()
    assert applied() is None
    assert applied(good) == [CALL]
    assert applied(good, b'{"message": {"tool') is None
    assert applied(good, reported=["own"]) == ["own"]


def test_a_call_left_over_from_a_timed_out_attempt_is_never_counted_for_the_next():
    recorder = Recorder()
    with recorder.attempt(1) as first:
        late = recorder.opened()
    with recorder.attempt(0.05) as second:
        pass
    assert late is first and "earlier attempt" in second.problem
    recorder.closed(late, b'{"message": {}}')
    outside = recorder.opened()
    recorder.closed(outside, b"")
    with recorder.attempt(1) as third:
        assert (outside, third.problem, third.model_calls) == (None, None, 0)


class FakeModel(BaseHTTPRequestHandler):
    seen: list = []

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.seen.append((self.path, self.headers.get("Authorization"), body))
        if self.path.endswith("/embeddings"):
            return self.reply(200, "application/json", b"not a chat reply")
        if body.get("fail"):
            return self.reply(429, "application/json", b'{"error": "slow down"}')
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for piece in ({"index": 0, "function": {"name": "lookup", "arguments": '{"key": '}}, {"index": 0, "function": {"arguments": '"pro"}'}}):
            self.wfile.write(f"data: {json.dumps(delta(piece))}\n\n".encode())
            self.wfile.flush()
            time.sleep(0.05)

    def reply(self, status, kind, data):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


AGENT = '''
import httpx

def answer(prompt, options):
    base, headers = "http://127.0.0.1:{port}/recorder/agent/v1", {{"Authorization": "Bearer sk-SECRET"}}
    httpx.post(base + "/embeddings", json={{"input": prompt}}, headers=headers)
    reply = httpx.post(base + "/chat/completions?trace=1", json={{"messages": [prompt]}}, headers=headers)
    assert reply.headers["content-type"] == "text/event-stream" and reply.text.count("data: ") == 2
    failed = httpx.post(base + "/chat/completions", json={{"fail": True}}, headers=headers)
    assert (failed.status_code, failed.json()) == (429, {{"error": "slow down"}})
    return "290"
'''


@pytest.fixture
def system(tmp_path, monkeypatch):
    """A client's agent whose only change is the address of its model."""
    model = ThreadingHTTPServer(("127.0.0.1", 0), FakeModel)
    threading.Thread(target=model.serve_forever, args=(0.02,), daemon=True).start()
    monkeypatch.setattr(FakeModel, "seen", [])
    monkeypatch.setattr(recorder_module, "_recorders", {})
    with ThreadingHTTPServer(("127.0.0.1", 0), FakeModel) as unused:
        port = unused.server_port
    module = f"recorded_{tmp_path.name.replace('-', '_')}"
    (tmp_path / f"{module}.py").write_text(AGENT.format(port=port))
    case = {"id": "price", "category": "x", "difficulty": "easy", "prompt": "Price?", "expected_answer": "290", "oracle_type": "exact_match",
            "metadata": {"tools_required": [CALL], "tools_forbidden": ["refund"]}}
    (tmp_path / "cases.jsonl").write_text(json.dumps(case))
    config = tmp_path / "llmrel.yaml"
    config.write_text(json.dumps({
        "version": 1, "defaults": {"repeat_count": 2}, "datasets": [{"id": "d", "path": "cases.jsonl"}],
        "targets": [{"id": "agent", "provider": "python", "model": "agent", "python": {"callable": f"{module}:answer"},
                     "recorder_upstream": f"http://127.0.0.1:{model.server_port}/"}]}))
    use_config(monkeypatch, config)
    yield config, port
    model.shutdown()
    model.server_close()


def test_a_ci_run_grades_the_tool_calls_of_an_unchanged_system(system, tmp_path):
    config, port = system
    out = tmp_path / "run.json"
    assert main(["run", "--config", str(config), "--out", str(out), "--min-pass-rate", "1", "--recorder-port", str(port)]) == 0
    assert [(path, key) for path, key, _ in FakeModel.seen[:2]] == [
        ("/v1/embeddings", "Bearer sk-SECRET"), ("/v1/chat/completions?trace=1", "Bearer sk-SECRET")]
    stored = everything_stored(tmp_path / "llmrel.duckdb")
    assert '"recorder": {"model_calls": 1}' in stored and "sk-SECRET" not in stored + out.read_text()


def test_the_recorder_reports_a_busy_address_an_unknown_target_and_a_model_that_is_down(system, tmp_path, capsys):
    config, port = system
    with recorder_server("127.0.0.1", port):
        assert main(["run", "--config", str(config), "--out", str(tmp_path / "o.json"), "--recorder-port", str(port)]) == 4
        assert "--recorder-port" in capsys.readouterr().err
        assert httpx.post(f"http://127.0.0.1:{port}/recorder/other/v1/chat/completions", json={}).status_code == 404
        config.write_text(config.read_text().replace("recorder_upstream\": \"http://127.0.0.1:", "recorder_upstream\": \"http://127.0.0.1:1/x"))
        reply = httpx.post(f"http://127.0.0.1:{port}/recorder/agent/v1/chat/completions", json={})
        assert reply.status_code == 502 and "127.0.0.1" not in reply.text


def test_the_setting_is_refused_where_there_is_no_system_to_record(system):
    config, _ = system
    data = json.loads(config.read_text())
    data["targets"] = [{"id": "m", "provider": "mock", "model": "mock-baseline", "recorder_upstream": "http://127.0.0.1:1"}]
    config.write_text(json.dumps(data))
    with pytest.raises(ConfigError, match="only valid for providers http and python"):
        load_config(config)
