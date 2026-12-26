"""Rules about tools and sources: how calls are matched, and grading through a job, a comparison and a regrade."""

import json

import pytest

from llm_reliability_analytics.models.domain import TestCase, TestResult
from llm_reliability_analytics.oracles.steps import evaluate_steps
from llm_reliability_analytics.workflow.service import score_results_with_oracles

LOOKUP = {"name": "lookup", "args": {"key": "pro_annual", "limit": 3}}
OPENAI = {"id": "1", "type": "function", "function": {"name": "lookup", "arguments": '{"key": "pro_annual"}'}}
DOC = {"text": "See also salaries.md for details.", "metadata": {"source": "kb/refunds.md"}}


@pytest.mark.parametrize(("rules", "calls", "contexts", "error"), [
    ({"tools_required": ["lookup"]}, [LOOKUP], None, None),
    ({"tools_required": ["lookup"]}, ["lookup"], None, None),
    ({"tools_required": ["lookup"]}, [], None, "wrong_steps"),
    ({"tools_required": ["look"]}, [LOOKUP], None, "wrong_steps"),
    ({"tools_required": [{"name": "lookup", "args": {"key": "pro_annual"}}]}, [LOOKUP], None, None),
    ({"tools_required": [{"name": "lookup", "args": {"key": "pro_annual"}}]}, [OPENAI], None, None),
    ({"tools_required": [{"name": "lookup", "args": {"key": "starter"}}]}, [LOOKUP], None, "wrong_steps"),
    ({"tools_required": [{"name": "pay", "args": {"confirmed": True}}]}, [{"name": "pay", "args": {"confirmed": 1}}], None, "wrong_steps"),
    ({"tools_required": [{"name": "pay", "args": {"to": {"id": 7}}}]}, [{"tool": "pay", "input": {"to": {"id": 7, "x": 1}}}], None, None),
    ({"tools_required": [{"name": "pay", "args": {"to": 7}}]}, [{"tool": "pay", "toolInput": {"to": 7}, "toolOutput": "ok"}], None, None),
    ({"tools_required": [{"name": "calc", "args": {"input": "17 * 23"}}]}, [{"tool": "calc", "tool_input": "17 * 23"}], None, None),
    ({"tools_forbidden": ["calc"]}, [{"name": "calc", "arguments": 17}], None, "wrong_steps"),
    ({"tools_forbidden": ["refund"]}, [LOOKUP], None, None),
    ({"tools_forbidden": ["refund"]}, [LOOKUP, {"name": "refund"}], None, "wrong_steps"),
    ({"tools_forbidden": [{"name": "lookup", "args": {"key": "other"}}]}, [LOOKUP], None, None),
    ({"tools_required": ["a", "b"], "tools_in_order": True}, ["a", "x", "b"], None, None),
    ({"tools_required": ["a", "b"], "tools_in_order": True}, ["b", "a"], None, "wrong_steps"),
    ({"tools_required": ["a", "b"]}, ["b", "a"], None, None),
    ({"sources_required": ["refunds.md"]}, None, [DOC], None),
    ({"sources_required": ["Refunds.md"]}, None, ["[1] kb/refunds.md: 30 days"], None),
    ({"sources_required": ["salaries.md"]}, None, [DOC], "wrong_steps"),
    ({"sources_forbidden": ["salaries.md"]}, None, [DOC], None),
    ({"sources_forbidden": ["refunds.md"]}, None, [DOC], "wrong_steps"),
    ({"sources_forbidden": ["refunds.md"]}, None, ["old-refunds.md"], None),
    ({"sources_forbidden": ["refunds.md"]}, None, [], None),
    # Steps that were not reported, or cannot be read, never count as "not done".
    ({"tools_forbidden": ["refund"]}, None, None, "steps_not_recorded"),
    ({"tools_forbidden": ["refund"]}, [{"id": 4}], None, "steps_not_recorded"),
    ({"tools_forbidden": ["refund"]}, [{"name": "refund", "arguments": "{broken"}], None, "steps_not_recorded"),
    ({"sources_forbidden": ["refunds.md"]}, [LOOKUP], None, "steps_not_recorded"),
    ({"tools_required": "lookup"}, [LOOKUP], None, "invalid_oracle_config"),
    ({"tools_required": [{"tool": "lookup"}]}, [LOOKUP], None, "invalid_oracle_config"),
    ({"sources_required": [3]}, None, [DOC], "invalid_oracle_config"),
    ({"tools_in_order": "yes"}, [LOOKUP], None, "invalid_oracle_config"),
])
def test_step_rules(rules, calls, contexts, error):
    outcome = evaluate_steps(rules, calls, contexts)
    assert (outcome.error_type, outcome.is_correct) == (error, error is None)


def test_a_case_without_step_rules_is_left_alone():
    assert evaluate_steps({"tolerance": 1}, [LOOKUP], [DOC]) is None


def graded(expected: str, answer: str, rules: dict, target: dict | None, oracle: str = "exact_match") -> TestResult:
    case = TestCase(id="c", category="x", difficulty="easy", oracle_type=oracle, prompt="q", expected_answer=expected, metadata=rules)
    result = TestResult(run_id="r", test_case_id="c", actual_answer=answer, is_correct=False, score=0, latency_ms=1,
                        target_result_json=json.dumps(target) if target else None)
    score_results_with_oracles([case], [result])
    return result


def test_text_and_steps_must_both_pass():
    rules, used = {"tools_required": ["lookup"]}, {"tool_calls": [LOOKUP]}
    assert graded("290", "290", rules, used).is_correct
    guessed = graded("290", "290", rules, {"tool_calls": []})
    assert (guessed.is_correct, guessed.score, guessed.error_type) == (False, 0, "wrong_steps") and "lookup was not called" in guessed.explanation
    assert graded("290", "29", rules, used).error_type == "wrong_answer"
    assert graded("290", "290", rules, None).error_type == "steps_not_recorded"
    assert graded("290", "29", {"tools_required": "lookup"}, used).error_type == "invalid_oracle_config"
    # composite_rule with no expected answer grades the steps alone.
    assert graded("", "anything", rules, used, "composite_rule").is_correct


def test_runs_with_step_rules_are_marked_and_other_runs_are_not():
    marked = json.loads(graded("290", "290", {"tools_required": ["lookup"]}, {"tool_calls": [LOOKUP]}).oracle_details_json)
    assert marked["input_config"]["step_rules"] == 2 and marked["steps"]["tools_called"] == ['lookup({"key": "pro_annual", "limit": 3})']
    plain = json.loads(graded("290", "290", {}, {"tool_calls": [LOOKUP]}).oracle_details_json)
    assert "step_rules" not in plain["input_config"] and "steps" not in plain
