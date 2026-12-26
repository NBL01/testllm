"""The `python` target: a config-named function through a job, its errors, and that requests cannot name one."""

import json
import sys
import time
from pathlib import Path

import pytest

from llm_reliability_analytics.ingestion.config_loader import ConfigError, load_config
from llm_reliability_analytics.runner.llm_client import LLMConnectionError, LLMRequestError, LLMServiceUnavailableError
from llm_reliability_analytics.runner.python_target import build_python_client
from llm_reliability_analytics.storage.evaluation_job_repository import EvaluationJobCreate
from llm_reliability_analytics.storage.trace_repository import fetch_traces_page
from llm_reliability_analytics.workflow.evaluation_jobs import check_target, create_job, get_job, get_run_evidence, run_job
from support import RAW, isolated, use_config  # noqa: F401 - isolated is an autouse fixture

ADAPTER = '''
import time
calls = []

def answer(prompt, options):
    calls.append(options)
    return {"output": "4", "contexts": ["doc"], "tool_calls": [{"name": "search"}]}

def text(prompt, options): return "plain"
def zero(prompt, options): return {"output": 0}
def broken(prompt, options): raise KeyError("no such customer")
def down(prompt, options): raise ConnectionError("agent is down")
def leaves(prompt, options): raise SystemExit(3)
def slow(prompt, options): time.sleep(30)
def wrong(prompt, options): return {"answer": "4"}
def nothing(prompt, options): return None
class Reply: pass
def opaque(prompt, options): return {"output": Reply()}
async def coroutine(prompt, options): return "x"
not_a_function = 3
'''


@pytest.fixture
def config(tmp_path, monkeypatch):
    """Writes the adapter under a name of its own, because Python imports a module once per process."""
    module = f"adapter_{tmp_path.name.replace('-', '_')}"
    (tmp_path / f"{module}.py").write_text(ADAPTER)
    monkeypatch.setattr(sys, "path", list(sys.path))

    def write(function: str, **extra) -> Path:
        target = {"id": "agent", "provider": "python", "model": "support-agent", "python": {"callable": f"{module}:{function}"}, **extra}
        path = tmp_path / "llmrel.yaml"
        path.write_text(json.dumps({"version": 1, "targets": [target], "defaults": {"repeat_count": 2, "seed": 7},
                                    "datasets": [{"id": "d", "path": str(RAW / "sample_test_cases.jsonl")}]}))
        use_config(monkeypatch, path)
        return path

    write.module = module
    return write


def client(path: Path, timeout: float = 5.0):
    return build_python_client(load_config(path).targets[0], timeout_seconds=timeout)


def job_payload() -> EvaluationJobCreate:
    return EvaluationJobCreate(input_path=str(RAW / "sample_test_cases.jsonl"), limit=2, target_id="agent")


def test_a_job_runs_the_function_and_stores_what_it_returned(config):
    config("answer")
    job = create_job(job_payload())
    run_job(job.job_id)
    assert get_job(job.job_id).status == "completed"
    run, rows = get_run_evidence(get_job(job.job_id).linked_run_id)
    assert (run["provider"], run["model_name"], len(rows)) == ("python", "support-agent", 4)
    _, traces = fetch_traces_page(run_id=run["id"], only_failed=False, max_rows=1, include_target_result=True)
    stored = traces[0]["target_result"]
    assert (rows[0].actual_answer, stored["contexts"], stored["tool_calls"]) == ("4", ["doc"], [{"name": "search"}])
    calls = sys.modules[config.module].calls
    assert [call["seed"] for call in calls] == [7, 8, 7, 8]
    assert calls[0].keys() == {"model", "temperature", "max_tokens", "top_p", "timeout", "seed", "settings", "session_id"}
    assert len({call["session_id"] for call in calls}) == 4


def test_plain_text_and_falsy_outputs_are_kept(config):
    assert client(config("text")).generate("p") == "plain"
    assert client(config("zero")).generate("p") == "0"


@pytest.mark.parametrize("function, error, message", [
    ("broken", LLMRequestError, "KeyError: 'no such customer'"), ("leaves", LLMRequestError, "SystemExit: 3"),
    ("down", LLMConnectionError, "agent is down"), ("wrong", LLMRequestError, "expected an object with key 'output' at $, received an object with keys answer"),
    ("nothing", LLMRequestError, "received null"), ("coroutine", LLMRequestError, "coroutine is not JSON serializable"),
    ("opaque", LLMRequestError, "Reply is not JSON serializable")])
def test_failures_name_the_cause(config, function, error, message):
    with pytest.raises(error, match="python target 'agent'") as caught:
        client(config(function)).generate("p")
    assert message in str(caught.value) and caught.value.generation is not None


def test_a_hung_function_times_out(config):
    start = time.monotonic()
    with pytest.raises(LLMServiceUnavailableError, match="timed out after 0.2 s"):
        client(config("slow"), timeout=0.2).generate("p")
    assert time.monotonic() - start < 5


def test_connection_error_stops_the_run_and_other_errors_do_not(config):
    config("down")
    job = create_job(job_payload())
    with pytest.raises(Exception, match="agent is down"):
        run_job(job.job_id)
    assert get_job(job.job_id).status == "failed"
    config("broken")
    job = create_job(job_payload())
    run_job(job.job_id)
    assert get_job(job.job_id).status == "completed"
    _, rows = get_run_evidence(get_job(job.job_id).linked_run_id)
    assert {row.error_type for row in rows} == {"LLMRequestError"}


@pytest.mark.parametrize("name, message", [("absent", "has no function absent"), ("not_a_function", "has no function not_a_function")])
def test_a_wrong_function_is_refused_at_creation(config, name, message):
    config(name)
    with pytest.raises(ValueError, match=message):
        create_job(job_payload())


def test_a_missing_module_and_a_misplaced_block_are_refused(config):
    config("answer", python={"callable": "no_such_module_xyz:answer"})
    with pytest.raises(ValueError, match="import failed .*no_such_module_xyz"):
        create_job(job_payload())
    for extra, message in (({"python": None}, "required for provider python"), ({"provider": "mock"}, "python is only valid for provider python"),
                           ({"python": {"callable": "os.system('x')"}}, "python.callable")):
        with pytest.raises(ConfigError, match=message):
            load_config(config("answer", **extra))


def test_a_request_cannot_name_a_function(monkeypatch):
    monkeypatch.delenv("LLM_RELIABILITY_CONFIG", raising=False)
    with pytest.raises(ValueError, match="only available through a configured target"):
        create_job(EvaluationJobCreate(input_path=str(RAW / "sample_test_cases.jsonl"), provider="python", model_name="os:system"))


def test_check_target_shows_the_result(config):
    config("answer")
    result = check_target("agent", "hi")
    assert (result.ok, result.output, result.contexts) == (True, "4", ["doc"])
    assert result.fingerprint["server_kind"] == "python" and result.fingerprint["weak"] is True


def test_step_rules_grade_saved_tool_calls_again(config):
    from llm_reliability_analytics.workflow.regrade import RegradeRequest, RuleEdit, regrade_job
    config("answer")
    job = create_job(job_payload())
    run_job(job.job_id)
    case_id = job.dataset_snapshot[0]["id"]

    def passed(**rules) -> set[bool]:
        edit = RuleEdit(test_case_id=case_id, oracle_type="composite_rule", expected_answer="", metadata=rules)
        return {item.is_correct for item in regrade_job(job.job_id, RegradeRequest(edits=[edit])).items if item.test_case_id == case_id}
    assert passed(tools_required=["search"], sources_required=["doc"]) == {True}
    assert passed(tools_forbidden=["search"]) == passed(tools_required=["refund"]) == {False}
