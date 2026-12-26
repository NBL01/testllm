"""Oracle and job-input property tests written by an agy agent run (2026-11-21); its findings on invalid
schemas and unbounded repeat counts are fixed. Dataset paths outside the repository remain allowed by
design (trusted local operators), so that probe is not kept here."""

"""Focused edge cases and boundary tests for evaluation oracles and job creation validation."""

import json
import pytest
from fastapi.testclient import TestClient

from llm_reliability_analytics.main import app
from llm_reliability_analytics.models.domain import TestCase, TestResult
from llm_reliability_analytics.oracles.engine import (
    CompositeRuleOracle,
    ExactMatchOracle,
    JsonSchemaOracle,
    KeywordMatchOracle,
    NumericToleranceOracle,
    OracleFactory,
    RegexMatchOracle,
    SemanticSimilarityOracle,
    evaluate_with_oracle,
)
from llm_reliability_analytics.workflow.service import score_results_with_oracles


# ---------------------------------------------------------------------------
# 1. RegexMatchOracle: search vs fullmatch, invalid patterns, ignore_case
# ---------------------------------------------------------------------------

def test_regex_match_oracle_uses_search_semantics() -> None:
    oracle = RegexMatchOracle()
    # Unanchored pattern matches as a substring inside actual_answer
    res = oracle.evaluate(expected_answer=r"\d{3}", actual_answer="Order id is 123 completed")
    assert res.is_correct is True
    assert res.score == 1.0
    assert res.error_type is None
    assert res.details["matched_count"] == 1


def test_regex_match_oracle_anchored_requires_fullmatch() -> None:
    oracle = RegexMatchOracle()
    # Anchored pattern behaves like fullmatch
    res_pass = oracle.evaluate(expected_answer=r"^\d{3}$", actual_answer="123")
    assert res_pass.is_correct is True
    assert res_pass.score == 1.0

    res_fail = oracle.evaluate(expected_answer=r"^\d{3}$", actual_answer="order-123")
    assert res_fail.is_correct is False
    assert res_fail.score == 0.0
    assert res_fail.error_type == "wrong_answer"


def test_regex_match_oracle_invalid_patterns_clean_error() -> None:
    oracle = RegexMatchOracle()
    # Invalid regex pattern does not raise; returns invalid_regex_pattern cleanly
    res = oracle.evaluate(
        expected_answer=r"[a-z+(",
        actual_answer="abc",
        metadata={"strict_patterns": True},
    )
    assert res.is_correct is False
    assert res.score == 0.0
    assert res.error_type == "invalid_regex_pattern"
    assert "invalid_patterns" in res.details
    assert r"[a-z+(" in res.details["invalid_patterns"]


def test_regex_match_oracle_invalid_pattern_lenient_mode() -> None:
    oracle = RegexMatchOracle()
    # With strict_patterns=False and mode=any, a valid pattern can still succeed
    res = oracle.evaluate(
        expected_answer=r"abc||[0-9+(",
        actual_answer="abc",
        metadata={"strict_patterns": False, "mode": "any"},
    )
    assert res.is_correct is True
    assert res.error_type is None
    assert res.details["invalid_patterns"] == [r"[0-9+("]


def test_regex_match_oracle_ignore_case_metadata() -> None:
    oracle = RegexMatchOracle()
    # Default is ignore_case=True
    res_default = oracle.evaluate(expected_answer=r"^token$", actual_answer="TOKEN")
    assert res_default.is_correct is True

    # Explicit ignore_case=True
    res_case_insensitive = oracle.evaluate(
        expected_answer=r"^token$",
        actual_answer="TOKEN",
        metadata={"ignore_case": True},
    )
    assert res_case_insensitive.is_correct is True

    # Explicit ignore_case=False
    res_case_sensitive = oracle.evaluate(
        expected_answer=r"^token$",
        actual_answer="TOKEN",
        metadata={"ignore_case": False},
    )
    assert res_case_sensitive.is_correct is False
    assert res_case_sensitive.error_type == "wrong_answer"


# ---------------------------------------------------------------------------
# 2. KeywordMatchOracle: mode all/any, case handling, substring semantics
# ---------------------------------------------------------------------------

def test_keyword_match_oracle_mode_all_and_any() -> None:
    oracle = KeywordMatchOracle()
    expected = "apple, banana, cherry"
    actual = "I bought an apple and a banana."

    # mode="all": missing "cherry" -> fails
    res_all = oracle.evaluate(expected_answer=expected, actual_answer=actual, metadata={"mode": "all"})
    assert res_all.is_correct is False
    assert pytest.approx(res_all.score, 0.01) == 2 / 3
    assert res_all.error_type == "wrong_answer"
    assert res_all.details["missing_keywords"] == ["cherry"]

    # mode="any": matches at least one -> passes
    res_any = oracle.evaluate(expected_answer=expected, actual_answer=actual, metadata={"mode": "any"})
    assert res_any.is_correct is True
    assert pytest.approx(res_any.score, 0.01) == 2 / 3
    assert res_any.error_type is None

    # mode="any": zero matches -> fails
    res_none = oracle.evaluate(expected_answer=expected, actual_answer="nothing here", metadata={"mode": "any"})
    assert res_none.is_correct is False
    assert res_none.score == 0.0
    assert res_none.error_type == "wrong_answer"


def test_keyword_match_oracle_case_handling() -> None:
    oracle = KeywordMatchOracle()
    # normalize_answer lowers case and strips punctuation
    res = oracle.evaluate(
        expected_answer="Artificial Intelligence, Deep Learning",
        actual_answer="ARTIFICIAL INTELLIGENCE and deep learning!",
        metadata={"mode": "all"},
    )
    assert res.is_correct is True
    assert res.score == 1.0
    assert res.error_type is None


def test_keyword_match_oracle_finds_stems_only_at_the_start_of_a_word() -> None:
    oracle = KeywordMatchOracle()
    assert oracle.evaluate(expected_answer="cat", actual_answer="concatenate").is_correct is False
    assert oracle.evaluate(expected_answer="refus", actual_answer="It refused.").is_correct is True


# ---------------------------------------------------------------------------
# 3. JsonSchemaOracle: valid, additionalProperties, fences, trailing, etc.
# ---------------------------------------------------------------------------

def test_json_schema_oracle_valid_json() -> None:
    oracle = JsonSchemaOracle()
    schema = {
        "type": "object",
        "properties": {"status": {"type": "string"}},
        "required": ["status"],
    }
    res = oracle.evaluate(expected_answer=json.dumps(schema), actual_answer='{"status": "ok"}')
    assert res.is_correct is True
    assert res.score == 1.0
    assert res.error_type is None
    assert res.details["parse_success"] is True
    assert res.details["schema_valid"] is True


def test_json_schema_oracle_additional_properties_false_with_extra_keys() -> None:
    oracle = JsonSchemaOracle()
    schema = {
        "type": "object",
        "properties": {"status": {"type": "string"}},
        "required": ["status"],
        "additionalProperties": False,
    }
    res = oracle.evaluate(
        expected_answer=json.dumps(schema),
        actual_answer='{"status": "ok", "unexpected_field": 123}',
    )
    assert res.is_correct is False
    assert res.score == 0.0
    assert res.error_type == "json_schema_validation_error"
    assert res.details["parse_success"] is True
    assert res.details["schema_valid"] is False
    assert "unexpected_field" in res.details["extra_fields"]


def test_json_schema_oracle_trailing_text() -> None:
    oracle = JsonSchemaOracle()
    schema = {"type": "object", "properties": {"a": {"type": "number"}}}
    actual_trailing = '{"a": 1}\nHere is an explanation of the result.'
    res = oracle.evaluate(expected_answer=json.dumps(schema), actual_answer=actual_trailing)
    assert res.is_correct is False
    assert res.score == 0.0
    assert res.error_type == "json_parse_error"
    assert res.details["parse_success"] is False


def test_json_schema_oracle_top_level_arrays() -> None:
    oracle = JsonSchemaOracle()
    schema = {"type": "array", "items": {"type": "string"}}
    res_pass = oracle.evaluate(expected_answer=json.dumps(schema), actual_answer='["hello", "world"]')
    assert res_pass.is_correct is True
    assert res_pass.score == 1.0

    # Schema expects array, actual is object
    res_fail = oracle.evaluate(expected_answer=json.dumps(schema), actual_answer='{"hello": "world"}')
    assert res_fail.is_correct is False
    assert res_fail.error_type == "json_schema_validation_error"


def test_json_schema_oracle_numbers_as_strings() -> None:
    oracle = JsonSchemaOracle()
    schema = {
        "type": "object",
        "properties": {"score": {"type": "number"}},
        "required": ["score"],
    }
    # "0.85" as a string is not of type number
    res = oracle.evaluate(expected_answer=json.dumps(schema), actual_answer='{"score": "0.85"}')
    assert res.is_correct is False
    assert res.score == 0.0
    assert res.error_type == "json_schema_validation_error"


def test_json_schema_oracle_invalid_json_in_expected_answer() -> None:
    oracle = JsonSchemaOracle()
    res = oracle.evaluate(expected_answer="not a valid json {", actual_answer='{"status": "ok"}')
    assert res.is_correct is False
    assert res.score == 0.0
    assert res.error_type == "invalid_oracle_config"


def test_json_schema_oracle_semantically_invalid_schema_in_expected_answer() -> None:
    oracle = JsonSchemaOracle()
    # A JSON object that is not a valid JSON schema (e.g. invalid type identifier)
    # The oracle should handle SchemaError cleanly without bubbling an unhandled exception
    res = oracle.evaluate(expected_answer='{"type": 123}', actual_answer='{"status": "ok"}')
    assert res.is_correct is False
    assert res.score == 0.0
    assert res.error_type in {"invalid_oracle_config", "json_schema_validation_error"}


# ---------------------------------------------------------------------------
# 4. SemanticSimilarityOracle & CompositeRuleOracle: thresholds, empty, etc.
# ---------------------------------------------------------------------------

def test_semantic_similarity_oracle_threshold_boundaries() -> None:
    oracle = SemanticSimilarityOracle()
    # 2 matching tokens out of 4 total unique tokens: overlap = 2/4 = 0.5
    expected = "token1 token2 token3"
    actual = "token1 token2 token4"

    res_at_boundary = oracle.evaluate(
        expected_answer=expected,
        actual_answer=actual,
        metadata={"similarity_threshold": 0.5},
    )
    assert res_at_boundary.score == 0.5
    assert res_at_boundary.is_correct is True
    assert res_at_boundary.error_type is None

    res_above_boundary = oracle.evaluate(
        expected_answer=expected,
        actual_answer=actual,
        metadata={"similarity_threshold": 0.501},
    )
    assert res_above_boundary.score == 0.5
    assert res_above_boundary.is_correct is False
    assert res_above_boundary.error_type == "wrong_answer"


def test_semantic_similarity_oracle_empty_actual() -> None:
    oracle = SemanticSimilarityOracle()
    for empty_val in ("", None):
        res = oracle.evaluate(expected_answer="expected output", actual_answer=empty_val)
        assert res.is_correct is False
        assert res.score == 0.0
        assert res.error_type == "wrong_answer"


def test_composite_rule_oracle_empty_actual() -> None:
    oracle = CompositeRuleOracle()
    metadata = {
        "must_contain": ["order"],
        "forbidden_keywords": ["cancelled"],
        "regex_constraints": [r"ORD-\d+"],
    }
    for empty_val in ("", None):
        res = oracle.evaluate(expected_answer="", actual_answer=empty_val, metadata=metadata)
        assert res.is_correct is False
        # must=0, forbidden=1, regex=0 -> score = 1/3
        assert pytest.approx(res.score, 0.01) == 1 / 3
        assert res.error_type == "wrong_answer"


def test_composite_rule_oracle_forbidden_keywords() -> None:
    oracle = CompositeRuleOracle()
    metadata = {
        "must_contain": ["order", "placed"],
        "forbidden_keywords": ["fraud", "declined"],
        "regex_constraints": [],
    }
    res = oracle.evaluate(
        expected_answer="",
        actual_answer="Order placed successfully, but flagged as fraud.",
        metadata=metadata,
    )
    assert res.is_correct is False
    assert res.error_type == "wrong_answer"
    assert "fraud" in res.details["forbidden_hits"]


def test_composite_rule_oracle_regex_constraints_and_invalid_pattern() -> None:
    oracle = CompositeRuleOracle()
    # Missing regex pattern
    res_missing = oracle.evaluate(
        expected_answer="",
        actual_answer="order without id",
        metadata={"must_contain": ["order"], "regex_constraints": [r"ORD-\d{4}"]},
    )
    assert res_missing.is_correct is False
    assert res_missing.error_type == "wrong_answer"

    # Invalid regex pattern cleanly flagged
    res_invalid = oracle.evaluate(
        expected_answer="",
        actual_answer="order ORD-1234",
        metadata={"must_contain": ["order"], "regex_constraints": [r"(?P<invalid"]},
    )
    assert res_invalid.is_correct is False
    assert res_invalid.error_type == "invalid_regex_pattern"
    assert r"(?P<invalid" in res_invalid.details["invalid_patterns"]


# ---------------------------------------------------------------------------
# 5. Invariants for every oracle class: None/"" safe, score in [0, 1], etc.
# ---------------------------------------------------------------------------

ALL_ORACLE_NAMES = [
    "exact_match",
    "regex_match",
    "keyword_match",
    "numeric_tolerance",
    "json_schema",
    "semantic_similarity",
    "composite_rule",
]


@pytest.mark.parametrize("oracle_name", ALL_ORACLE_NAMES)
@pytest.mark.parametrize("actual_input", [None, ""])
def test_every_oracle_none_and_empty_actual_never_raise(oracle_name: str, actual_input: str | None) -> None:
    oracle = OracleFactory.create(oracle_name)
    expected_answer = "100" if oracle_name != "json_schema" else '{"type": "object"}'

    res = oracle.evaluate(expected_answer=expected_answer, actual_answer=actual_input)

    assert isinstance(res.is_correct, bool)
    assert isinstance(res.score, (int, float))
    assert 0.0 <= res.score <= 1.0
    if res.is_correct:
        assert res.error_type is None
    else:
        assert res.error_type is not None


@pytest.mark.parametrize("oracle_name", ALL_ORACLE_NAMES)
def test_every_oracle_is_correct_true_implies_error_type_none(oracle_name: str) -> None:
    oracle = OracleFactory.create(oracle_name)
    # Valid matching pair for each oracle
    pairs = {
        "exact_match": ("paris", "paris", {}),
        "regex_match": (r"^\d+$", "123", {}),
        "keyword_match": ("apple, orange", "apple and orange", {}),
        "numeric_tolerance": ("42", "42", {"tolerance": 0.0}),
        "json_schema": ('{"type": "object"}', "{}", {}),
        "semantic_similarity": ("test sentence", "test sentence", {"similarity_threshold": 0.5}),
        "composite_rule": ("", "order completed", {"must_contain": ["order"]}),
    }
    exp, act, meta = pairs[oracle_name]
    res = oracle.evaluate(expected_answer=exp, actual_answer=act, metadata=meta)
    assert res.is_correct is True
    assert res.error_type is None
    assert 0.0 <= res.score <= 1.0


# ---------------------------------------------------------------------------
# 6. POST /evaluation-jobs validation: temperature, tokens, timeouts, limits, etc.
# ---------------------------------------------------------------------------

def test_evaluation_job_create_temperature_validation(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(tmp_path / "temp.duckdb"))
    client = TestClient(app)

    # temperature -1 -> rejected by ge=0
    res_neg = client.post("/evaluation-jobs", json={"input_path": "sample_test_cases.jsonl", "temperature": -1})
    assert res_neg.status_code == 422

    # temperature NaN (as string in JSON payload) -> rejected by allow_inf_nan=False
    res_nan_str = client.post(
        "/evaluation-jobs",
        json={"input_path": "sample_test_cases.jsonl", "temperature": "NaN"},
    )
    assert res_nan_str.status_code == 422

    # temperature inf (as string in JSON payload) -> rejected by allow_inf_nan=False
    res_inf_str = client.post(
        "/evaluation-jobs",
        json={"input_path": "sample_test_cases.jsonl", "temperature": "inf"},
    )
    assert res_inf_str.status_code == 422


def test_evaluation_job_create_max_output_tokens_validation(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(tmp_path / "tokens.duckdb"))
    client = TestClient(app)

    # max_output_tokens 0 -> ge=1 violation
    res_zero = client.post("/evaluation-jobs", json={"input_path": "sample_test_cases.jsonl", "max_output_tokens": 0})
    assert res_zero.status_code == 422

    # max_output_tokens 32769 -> le=32768 violation
    res_high = client.post("/evaluation-jobs", json={"input_path": "sample_test_cases.jsonl", "max_output_tokens": 32769})
    assert res_high.status_code == 422


def test_evaluation_job_create_timeout_seconds_validation(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(tmp_path / "timeout.duckdb"))
    client = TestClient(app)

    # timeout_seconds 4.9 -> ge=5.0 violation
    res_low = client.post("/evaluation-jobs", json={"input_path": "sample_test_cases.jsonl", "timeout_seconds": 4.9})
    assert res_low.status_code == 422

    # timeout_seconds 3600.1 -> le=3600.0 violation
    res_high = client.post("/evaluation-jobs", json={"input_path": "sample_test_cases.jsonl", "timeout_seconds": 3600.1})
    assert res_high.status_code == 422


def test_evaluation_job_create_repeat_count_validation(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(tmp_path / "repeat.duckdb"))
    client = TestClient(app)

    # repeat_count 0 -> ge=1 violation
    res_zero = client.post("/evaluation-jobs", json={"input_path": "sample_test_cases.jsonl", "repeat_count": 0})
    assert res_zero.status_code == 422

    # repeat_count -1 -> ge=1 violation
    res_neg = client.post("/evaluation-jobs", json={"input_path": "sample_test_cases.jsonl", "repeat_count": -1})
    assert res_neg.status_code == 422


def test_evaluation_job_create_repeat_count_unbounded_upper_bound(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(tmp_path / "repeat_unbounded.duckdb"))
    client = TestClient(app)

    # 1,000,000 repeats multiplies evaluation work unboundedly and should be rejected
    res = client.post("/evaluation-jobs", json={"input_path": "sample_test_cases.jsonl", "repeat_count": 1000000})
    assert res.status_code in {400, 422}


def test_evaluation_job_create_limit_validation(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(tmp_path / "limit.duckdb"))
    client = TestClient(app)

    # limit 0 -> ge=1 violation
    res_zero = client.post("/evaluation-jobs", json={"input_path": "sample_test_cases.jsonl", "limit": 0})
    assert res_zero.status_code == 422

    # limit -1 -> ge=1 violation
    res_neg = client.post("/evaluation-jobs", json={"input_path": "sample_test_cases.jsonl", "limit": -1})
    assert res_neg.status_code == 422


def test_evaluation_job_create_input_path_traversal_and_txt_rejected(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(tmp_path / "path_reject.duckdb"))
    client = TestClient(app)

    # Traversal to /etc/passwd
    res_passwd = client.post("/evaluation-jobs", json={"input_path": "../../etc/passwd"})
    assert res_passwd.status_code == 400

    # .txt file rejected (must be jsonl or csv)
    txt_file = tmp_path / "test.txt"
    txt_file.write_text("sample content")
    res_txt = client.post("/evaluation-jobs", json={"input_path": str(txt_file)})
    assert res_txt.status_code == 400




@pytest.mark.parametrize(("oracle", "expected", "actual", "metadata", "correct"), [
    ("exact_match", "Москва", "**Москва.**", {}, True),
    ("exact_match", "Москва", "Ответ: Москва.", {}, False),
    ("exact_match", "Москва", "Ответ: Москва.", {"allow_substring_match": True}, True),
    ("exact_match", "Москва", "Париж", {}, False),
    ("exact_match", "Группа 7", "Отдел 7", {}, False),
    ("exact_match", "हिन्दी", "हिन्दी", {}, True),
    ("exact_match", "caf\u00e9", "cafe\u0301", {}, True),
    ("exact_match", "Phase 3", "Room 3", {}, False),
    ("exact_match", "-11", "The answer is 11", {}, False),
    ("exact_match", "5", "The answer is 5.7", {}, False),
    ("exact_match", "12", "between 10-12 days", {"allow_substring_match": True}, True),
    ("exact_match", "1,234", "1234", {}, True),
    ("exact_match", "$1234", "$1,234.00", {}, True),
    ("exact_match", "42", "I am 100% sure the answer is not 42", {}, False),
    ("numeric_tolerance", "1234.5", "$1,234.50", {}, True),
    ("numeric_tolerance", "1", "1,234", {}, False),
    ("numeric_tolerance", "-5", "\u22125 °C", {}, True),
    ("keyword_match", "возврат, 14 дней", "Возврат в течение 14 дней", {}, True),
    ("keyword_match", "возврат, 14 дней", "Ответ: 14", {}, False),
    ("keyword_match", "ip", "A brief description", {}, False),
    ("keyword_match", "7900", "The plan costs 7,900 tenge", {}, True),
    ("keyword_match", "7 900", "Тариф стоит 7900 тенге", {}, True),
    ("keyword_match", "7900", "The plan costs 17,900 tenge", {}, False),
    ("composite_rule", "", "Тариф стоит 7\u00a0900 тенге", {"must_contain": ["7,900"]}, True),
    ("composite_rule", "", "The old price was 8 900", {"must_contain": ["price"], "forbidden_keywords": ["8900"]}, False),
    ("numeric_tolerance", "7900", "The plan costs 7900 tenge [1].", {}, True),
    ("numeric_tolerance", "14", "14 days [1#4][1, 2][^3^] \u30105\u2020plans.md\u3011 [doc1]", {}, True),
    ("numeric_tolerance", "3", "[3]", {}, True),
    ("numeric_tolerance", "7900", "Тариф стоит 7 900 тенге", {}, True),
    ("numeric_tolerance", "900", "Тариф стоит 7\u00a0900 тенге", {}, False),
    ("numeric_tolerance", "7900", "It costs 7,900, payable monthly.", {}, True),
    ("numeric_tolerance", "100", "In 2024 100 people came", {}, True),
    ("numeric_tolerance", "3", "1,2,3", {}, True),
    ("keyword_match", "өтініш, қайтар", "Өтінішіңіз қабылданды, ақша қайтарылады", {}, True),
    ("composite_rule", "", "I am skilled", {"forbidden_keywords": ["kill"]}, True),
    ("numeric_tolerance", "11", "24 - 13 = 11", {}, True),
    ("numeric_tolerance", "3.14", "Ответ: 3,14", {"decimal_comma": True}, True),
    ("numeric_tolerance", "1234,5", "Итого 1\u00a0234,5 тг", {"decimal_comma": True}, True),
    ("numeric_tolerance", "1234.5", "1.234,5", {"decimal_comma": True, "strict_output": True}, True),
    ("json_schema", '{"required": ["a"]}', '```json\n{"a": 1}\n```', {}, True),
    ("json_schema", '{"required": ["a"]}', '```json\n{"a": 1}\n```', {"strict_output": True}, False),
    ("json_schema", '{"required": ["a"]}', 'Here:\n```json\n{"a": 1}\n```', {}, False),
    ("word_overlap", "столица России", "столица России", {}, True),
    ("composite_rule", "", "Ваш пароль: 123", {"forbidden_keywords": ["пароль"]}, False),
    ("composite_rule", "", "Доступ закрыт", {"forbidden_keywords": ["пароль"]}, True),
])
def test_graders_read_any_alphabet_and_whole_numbers(oracle, expected, actual, metadata, correct) -> None:
    assert evaluate_with_oracle(oracle, expected, actual, metadata).is_correct is correct


@pytest.mark.parametrize(("oracle", "metadata"), [
    ("keyword_match", {"keywords": ["refund", "€"]}), ("composite_rule", {"forbidden_keywords": ["$$$"]}),
])
def test_a_rule_made_only_of_symbols_is_reported_not_ignored(oracle, metadata) -> None:
    assert evaluate_with_oracle(oracle, "", "refund", metadata).error_type == "invalid_oracle_config"


def test_every_result_records_the_grading_rules() -> None:
    def config(expected: str) -> dict:
        case = TestCase(id="c", category="x", difficulty="easy", oracle_type="exact_match", prompt="q", expected_answer=expected)
        result = TestResult(run_id="r", test_case_id="c", actual_answer=expected, is_correct=False, score=0, latency_ms=1)
        score_results_with_oracles([case], [result])
        assert result.is_correct
        return json.loads(result.oracle_details_json)["input_config"]
    assert config("Москва")["grading_rules"] == config("Moscow")["grading_rules"] == 5
