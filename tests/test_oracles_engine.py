import json

import pytest

from llm_reliability_analytics.oracles.engine import (
    CompositeRuleOracle,
    ExactMatchOracle,
    JsonSchemaOracle,
    KeywordMatchOracle,
    NumericToleranceOracle,
    OracleFactory,
    RegexMatchOracle,
    SemanticSimilarityOracle,
    WordOverlapOracle,
    evaluate_with_oracle,
)


def test_exact_match_oracle_supports_normalization_and_multi_answers() -> None:
    oracle = ExactMatchOracle()
    result = oracle.evaluate(
        expected_answer="Paris || City of Paris",
        actual_answer="  city, of PARIS! ",
    )
    assert result.is_correct is True
    assert result.score == 1.0
    assert result.explanation is not None
    assert result.error_type is None
    assert result.details["comparison_result"] == "exact_match"


def test_exact_match_oracle_partial_scoring() -> None:
    oracle = ExactMatchOracle()
    result = oracle.evaluate(
        expected_answer="capital of france",
        actual_answer="the capital france",
    )
    assert result.is_correct is False
    assert 0.0 < result.score < 1.0


def test_exact_match_oracle_finds_the_answer_in_text_when_asked() -> None:
    oracle = ExactMatchOracle()
    result = oracle.evaluate(
        expected_answer="4",
        actual_answer="2 + 2 = 4.",
        metadata={"allow_substring_match": True},
    )
    assert result.is_correct is True
    assert result.score == 1.0
    assert result.details["comparison_result"] == "contains_match"


@pytest.mark.parametrize(("expected", "actual"), [("4", "2 + 2 = 4."), ("Paris", "It is definitely not Paris"),
                                                  ("10", "The total answer is 10 items."), ("$1234", "about $1,234")])
def test_exact_match_rejects_the_answer_inside_other_text_and_names_the_option(expected, actual) -> None:
    result = ExactMatchOracle().evaluate(expected_answer=expected, actual_answer=actual)
    assert (result.is_correct, result.score, result.error_type) == (False, 0.0, "format_violation")
    assert "set allow_substring_match" in result.explanation


def test_regex_match_oracle_with_multiple_patterns_partial_score() -> None:
    oracle = RegexMatchOracle()
    result = oracle.evaluate(
        expected_answer=r"^order-\d{3}$||invoice-\d{2}",
        actual_answer="order-123",
        metadata={"mode": "all"},
    )
    assert result.is_correct is False
    assert result.score == 0.5
    assert result.details["matched_count"] == 1


def test_regex_match_oracle_invalid_pattern_edge_case() -> None:
    oracle = RegexMatchOracle()
    result = oracle.evaluate(
        expected_answer=r"order-\d+||(",
        actual_answer="order-123",
        metadata={"mode": "any", "strict_patterns": True},
    )
    assert result.is_correct is False
    assert result.score == 0.5
    assert "invalid_patterns" in (result.explanation or "")
    assert result.error_type == "invalid_regex_pattern"


def test_regex_match_oracle() -> None:
    oracle = RegexMatchOracle()
    result = oracle.evaluate(expected_answer=r"^order-\d{3}$", actual_answer="order-123")
    assert result.is_correct is True
    assert result.score == 1.0


def test_keyword_match_oracle() -> None:
    oracle = KeywordMatchOracle()
    result = oracle.evaluate(
        expected_answer="reliability, accuracy, latency",
        actual_answer="This report includes reliability and latency metrics.",
        metadata={"mode": "any"},
    )
    assert result.is_correct is True
    assert 0.0 < result.score < 1.0
    assert "Matched" in (result.explanation or "")
    assert result.details["coverage"] == result.score


def test_keyword_match_uses_normalization() -> None:
    oracle = KeywordMatchOracle()
    result = oracle.evaluate(
        expected_answer="hello world",
        actual_answer="HELLO, world!!!",
        metadata={"keywords": ["hello world"], "mode": "all"},
    )
    assert result.is_correct is True
    assert result.score == 1.0


def test_numeric_tolerance_oracle() -> None:
    oracle = NumericToleranceOracle()
    result = oracle.evaluate(
        expected_answer="100.0",
        actual_answer="100.4",
        metadata={"tolerance": 0.5},
    )
    assert result.is_correct is True
    assert result.score == 1.0
    assert result.details["absolute_difference"] is not None


def test_numeric_tolerance_supports_multiple_valid_answers() -> None:
    oracle = NumericToleranceOracle()
    result = oracle.evaluate(
        expected_answer="3.1415",
        actual_answer="3.14",
        metadata={"valid_answers": ["3.1415", "3.14"], "tolerance": 0.0},
    )
    assert result.is_correct is True
    assert result.score == 1.0


def test_json_schema_oracle() -> None:
    oracle = JsonSchemaOracle()
    schema = {
        "type": "object",
        "properties": {"name": {"type": "string"}, "score": {"type": "number"}},
        "required": ["name", "score"],
    }
    result = oracle.evaluate(
        expected_answer="{}",
        actual_answer='{"name":"alice","score":0.82}',
        metadata={"schema": schema},
    )
    assert result.is_correct is True
    assert result.score == 1.0
    assert result.details["parse_success"] is True
    assert result.details["schema_valid"] is True


def test_word_overlap_oracle() -> None:
    oracle = WordOverlapOracle()
    result = oracle.evaluate(
        expected_answer="renewable energy reduces emissions",
        actual_answer="renewable sources reduce carbon emissions",
        metadata={"similarity_threshold": 0.25},
    )
    assert result.is_correct is True
    assert 0.0 <= result.score <= 1.0
    assert result.details["comparison_type"] == "word_overlap"
    assert "token overlap" in (result.explanation or "")
    assert SemanticSimilarityOracle is WordOverlapOracle


def test_composite_rule_oracle_success_case() -> None:
    oracle = CompositeRuleOracle()
    result = oracle.evaluate(
        expected_answer="",
        actual_answer="Order ID: ORD-123 status: confirmed",
        metadata={
            "must_contain": ["order", "confirmed"],
            "forbidden_keywords": ["cancelled"],
            "regex_constraints": [r"ORD-\d{3}"],
        },
    )
    assert result.is_correct is True
    assert result.score == 1.0


def test_composite_rule_oracle_forbidden_keyword_edge_case() -> None:
    oracle = CompositeRuleOracle()
    result = oracle.evaluate(
        expected_answer="",
        actual_answer="Order is confirmed but then cancelled",
        metadata={
            "must_contain": ["order", "confirmed"],
            "forbidden_keywords": ["cancelled"],
            "regex_constraints": [],
        },
    )
    assert result.is_correct is False
    assert result.score < 1.0


def test_composite_rule_oracle_invalid_regex_edge_case() -> None:
    oracle = CompositeRuleOracle()
    result = oracle.evaluate(
        expected_answer="",
        actual_answer="Order ID: ORD-123",
        metadata={"regex_constraints": ["("]},
    )
    assert result.is_correct is False
    assert "invalid_patterns" in (result.explanation or "")
    assert result.error_type == "invalid_regex_pattern"


def test_oracle_factory_selects_correct_type() -> None:
    oracle = OracleFactory.create("keyword_match")
    result = oracle.evaluate(
        expected_answer="llm, reliability",
        actual_answer="We evaluate llm systems for reliability.",
    )
    assert result.is_correct is True


def test_oracle_factory_supports_new_oracles() -> None:
    assert isinstance(OracleFactory.create("word_overlap"), WordOverlapOracle)
    assert isinstance(OracleFactory.create("semantic_similarity"), WordOverlapOracle)
    assert isinstance(OracleFactory.create("semantic_match"), WordOverlapOracle)
    assert isinstance(OracleFactory.create("composite_rule"), CompositeRuleOracle)

    direct = evaluate_with_oracle(
        oracle_type="word_overlap",
        expected_answer="renewable energy reduces emissions",
        actual_answer="renewable sources reduce carbon emissions",
        metadata={"similarity_threshold": 0.25},
    )
    aliased = evaluate_with_oracle(
        oracle_type="semantic_similarity",
        expected_answer="renewable energy reduces emissions",
        actual_answer="renewable sources reduce carbon emissions",
        metadata={"similarity_threshold": 0.25},
    )
    assert aliased == direct


def test_numeric_strict_output_rejects_extra_text_as_format_violation() -> None:
    oracle = NumericToleranceOracle()
    strict = {"tolerance": 0.0, "strict_output": True}
    # Correct final answer inside an equation: a format failure, not a wrong calculation.
    shown_work = oracle.evaluate(expected_answer="11", actual_answer="24 - 13 = 11", metadata=strict)
    assert (shown_work.is_correct, shown_work.error_type) == (False, "format_violation")
    assert "last number found: 11" in shown_work.explanation
    # The first-number fallback used to pass non-compliant text like this one.
    accidental = oracle.evaluate(expected_answer="11", actual_answer="11, since 24 - 13 = 11", metadata=strict)
    assert accidental.is_correct is False
    assert oracle.evaluate(expected_answer="11", actual_answer=" 11 ", metadata=strict).is_correct is True
    # Without strict_output the default lenient extraction is unchanged.
    assert oracle.evaluate(expected_answer="11", actual_answer="11, since 24 - 13 = 11", metadata={"tolerance": 0.0}).is_correct is True


def test_strict_numeric_scoring_records_the_effective_config() -> None:
    import json
    from llm_reliability_analytics.models.domain import TestCase as Case, TestResult as Result
    from llm_reliability_analytics.workflow.service import score_results_with_oracles

    case = Case(id="n1", category="math", difficulty="easy", prompt="24 - 13?", expected_answer="11",
                oracle_type="numeric_tolerance", metadata={"tolerance": 0.0, "strict_output": True})
    result = Result(run_id="r", test_case_id="n1", category="math", actual_answer="24 - 13 = 11",
                    is_correct=False, score=0.0, latency_ms=1.0)
    score_results_with_oracles(test_cases=[case], results=[result])
    assert result.error_type == "format_violation"
    assert json.loads(result.oracle_details_json)["input_config"] == {**case.metadata, "grading_rules": 3}
    assert "grading_rules" not in case.metadata  # the frozen case itself is untouched


def test_exact_match_compares_plain_numbers_numerically() -> None:
    oracle = ExactMatchOracle()
    assert oracle.evaluate(expected_answer="11", actual_answer="-11").is_correct is False  # sign was normalized away
    assert oracle.evaluate(expected_answer="-11", actual_answer="11").is_correct is False
    assert oracle.evaluate(expected_answer="11", actual_answer="11.0").is_correct is True
    assert oracle.evaluate(expected_answer="10", actual_answer="1e1").is_correct is True
    assert oracle.evaluate(expected_answer="Paris", actual_answer="paris").is_correct is True  # text path unchanged


def test_json_schema_never_fetches_a_remote_reference(monkeypatch) -> None:
    opened: list = []
    monkeypatch.setattr("urllib.request.urlopen", opened.append)
    remote = evaluate_with_oracle("json_schema", "", "1", {"schema": {"$ref": "http://127.0.0.1:9/schema.json"}})
    assert (remote.is_correct, remote.error_type) == (False, "invalid_oracle_config") and "schema.json" in remote.explanation
    assert opened == []
    local = {"$defs": {"word": {"type": "string"}}, "$ref": "#/$defs/word"}
    assert evaluate_with_oracle("json_schema", "", '"x"', {"schema": local}).is_correct
    meta = {"$ref": "https://json-schema.org/draft/2020-12/schema"}
    assert evaluate_with_oracle("json_schema", "", '{"type": "string"}', {"schema": meta}).is_correct


@pytest.mark.parametrize(("oracle_type", "answer", "metadata", "error_type", "reason"), [
    ("regex_match", "a" * 45 + "!", {"valid_patterns": ["^(a|aa)+$"]}, "invalid_regex_pattern", "stopped after"),
    ("composite_rule", "a" * 45 + "!", {"regex_constraints": ["^(a|aa)+$"]}, "invalid_regex_pattern", "stopped after"),
    ("json_schema", json.dumps("a" * 45 + "!"), {"schema": {"type": "string", "pattern": "^(a|aa)+$"}}, "invalid_oracle_config", "timed out"),
])
def test_a_pattern_that_never_ends_is_stopped_and_named(monkeypatch, oracle_type, answer, metadata, error_type, reason) -> None:
    monkeypatch.setattr("llm_reliability_analytics.oracles.engine.PATTERN_TIMEOUT_SECONDS", 0.05)
    stopped = evaluate_with_oracle(oracle_type, "", answer, metadata)
    assert (stopped.is_correct, stopped.error_type) == (False, error_type) and reason in stopped.explanation


def test_json_schema_pattern_still_checks_strings_only() -> None:
    schema = {"schema": {"$schema": "http://json-schema.org/draft-07/schema#", "pattern": "^ORD-[0-9]+$"}}
    assert [evaluate_with_oracle("json_schema", "", answer, schema).error_type for answer in ('"ORD-1"', '"x"', "7")] == [
        None, "json_schema_validation_error", None]
