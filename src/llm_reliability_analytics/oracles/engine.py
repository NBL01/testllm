import json
import re
from abc import ABC, abstractmethod
from typing import Any

import regex
from jsonschema import SchemaError as JsonSchemaDefinitionError
from jsonschema import ValidationError as JsonSchemaValidationError
from jsonschema import validate
from jsonschema.validators import extend, validator_for
from jsonschema_specifications import REGISTRY as SPECIFICATIONS
from pydantic import BaseModel, Field
from referencing.exceptions import Unresolvable

from llm_reliability_analytics.oracles.normalization import normalize_answer

PATTERN_TIMEOUT_SECONDS = 1.0
DEFAULT_SIMILARITY_THRESHOLD = 0.6


class OracleEvaluation(BaseModel):
    is_correct: bool
    score: float
    error_type: str | None = None
    explanation: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)


class BaseOracle(ABC):
    @abstractmethod
    def evaluate(
        self,
        expected_answer: str,
        actual_answer: str | None,
        metadata: dict[str, Any] | None = None,
    ) -> OracleEvaluation:
        """Evaluate actual answer against expected answer and return trace details."""


class ExactMatchOracle(BaseOracle):
    def evaluate(
        self,
        expected_answer: str,
        actual_answer: str | None,
        metadata: dict[str, Any] | None = None,
    ) -> OracleEvaluation:
        metadata = metadata or {}
        actual_normalized = normalize_answer(actual_answer)
        valid_answers = _extract_valid_answers(expected_answer, metadata)
        normalized_candidates = [normalize_answer(answer) for answer in valid_answers if normalize_answer(answer)]
        allow_substring_match = bool(metadata.get("allow_substring_match", False))
        number_tolerance = float(metadata.get("number_tolerance", 0.0))

        if not normalized_candidates:
            return OracleEvaluation(
                is_correct=False,
                score=0.0,
                error_type="invalid_oracle_config",
                explanation="No valid expected answers were provided.",
                details={
                    "expected_normalized": [],
                    "actual_normalized": actual_normalized,
                    "comparison_result": "no_expected_candidates",
                },
            )

        actual_number = _parse_bare_number(actual_answer or "")
        expected_numbers = [_parse_bare_number(answer) for answer in valid_answers]
        if actual_number is not None and expected_numbers and all(value is not None for value in expected_numbers):
            # Normalization drops signs ("-11" -> "11"), so plain numbers are compared as numbers.
            closest = min(expected_numbers, key=lambda value: abs(value - actual_number))
            difference = abs(closest - actual_number)
            matched = difference <= number_tolerance
            return OracleEvaluation(
                is_correct=matched,
                score=1.0 if matched else 0.0,
                error_type=None if matched else "wrong_answer",
                explanation="Numeric value matches expected answer within tolerance." if matched
                else f"Numeric answer differs from the expected value by {difference:g}.",
                details={
                    "expected_normalized": normalized_candidates,
                    "actual_normalized": actual_normalized,
                    "comparison_result": "numeric_equivalent" if matched else "numeric_mismatch",
                    "expected_value": closest,
                    "actual_value": actual_number,
                    "absolute_difference": difference,
                    "number_tolerance": number_tolerance,
                },
            )

        if expected_numbers and all(value is not None for value in expected_numbers):
            # Text matching drops signs and decimal points, so a number must also occur in the answer as a number.
            found = _numbers(actual_answer or "")
            text_candidates = [normalize_answer(answer) for answer, value in zip(valid_answers, expected_numbers)
                               if any(abs(value - number) <= number_tolerance for number in found)]
        else:
            text_candidates = normalized_candidates

        matched_candidate = next((candidate for candidate in text_candidates if actual_normalized == candidate), None)
        if matched_candidate is not None:
            return OracleEvaluation(
                is_correct=True,
                score=1.0,
                error_type=None,
                explanation="Exact normalized match.",
                details={
                    "expected_normalized": normalized_candidates,
                    "actual_normalized": actual_normalized,
                    "comparison_result": "exact_match",
                    "matched_candidate": matched_candidate,
                },
            )

        numeric_candidates = [value for value in (_parse_number(answer) for answer in valid_answers if not any(char.isalpha() for char in answer))
                              if value is not None]
        numbers = _numbers(actual_answer or "")
        same_number = bool(numbers) and any(abs(value - numbers[-1]) <= number_tolerance for value in numeric_candidates)
        contained = next((candidate for candidate in text_candidates if _contains_normalized_phrase(actual_normalized, candidate)), None)
        if contained is not None or same_number:
            # "$1,234" is the number 1234 written differently, not a number inside other text.
            only_number = same_number and len(numbers) == 1 and not any(char.isalpha() for char in actual_answer or "")
            is_correct = only_number or allow_substring_match
            return OracleEvaluation(
                is_correct=is_correct,
                score=1.0 if is_correct else 0.0,
                error_type=None if is_correct else "format_violation",
                explanation="Numeric value matches expected answer within tolerance." if only_number
                else "Expected answer found inside the model output." if is_correct
                else "The expected answer appears inside other text; set allow_substring_match to accept that.",
                details={
                    "expected_normalized": normalized_candidates,
                    "actual_normalized": actual_normalized,
                    "comparison_result": "numeric_equivalent" if only_number else "contains_match" if is_correct else "contains_match_not_allowed",
                    "matched_candidate": contained,
                },
            )

        best_similarity = max(_token_overlap_score(candidate, actual_normalized) for candidate in normalized_candidates)
        partial_threshold = float(metadata.get("partial_threshold", 0.85))
        partial_as_correct = bool(metadata.get("partial_as_correct", False))
        is_correct = partial_as_correct and best_similarity >= partial_threshold
        comparison_result = "partial_match" if best_similarity > 0 else "no_match"

        return OracleEvaluation(
            is_correct=is_correct,
            score=best_similarity,
            error_type=None if is_correct else "wrong_answer",
            explanation=f"Exact match not found. Best overlap={best_similarity:.3f}.",
            details={
                "expected_normalized": normalized_candidates,
                "actual_normalized": actual_normalized,
                "comparison_result": comparison_result,
                "partial_threshold": partial_threshold,
                "partial_as_correct": partial_as_correct,
            },
        )


def _search_patterns(patterns: list[str], text: str, metadata: dict[str, Any]) -> tuple[list[tuple[str, regex.Match]], dict[str, str]]:
    """The patterns that matched, and the reason for each one that cannot be used."""
    flags = regex.IGNORECASE if metadata.get("ignore_case", True) else 0
    matches: list[tuple[str, regex.Match]] = []
    invalid: dict[str, str] = {}
    for pattern in patterns:
        try:
            match = regex.search(pattern, text, flags=flags, timeout=PATTERN_TIMEOUT_SECONDS)
        except regex.error as exc:
            invalid[pattern] = str(exc)
        except TimeoutError:
            invalid[pattern] = f"stopped after {PATTERN_TIMEOUT_SECONDS:g} s"
        else:
            if match:
                matches.append((pattern, match))
    return matches, invalid


def _name_invalid(patterns: dict[str, str]) -> str:
    return "invalid_patterns: " + ", ".join(f"{pattern!r} ({reason})" for pattern, reason in patterns.items())


def _schema_pattern(validator, pattern, instance, _schema):
    """The JSON Schema `pattern` keyword with the same time limit."""
    if validator.is_type(instance, "string") and not regex.search(pattern, instance, timeout=PATTERN_TIMEOUT_SECONDS):
        yield JsonSchemaValidationError(f"{instance!r} does not match {pattern!r}")


class RegexMatchOracle(BaseOracle):
    def evaluate(
        self,
        expected_answer: str,
        actual_answer: str | None,
        metadata: dict[str, Any] | None = None,
    ) -> OracleEvaluation:
        metadata = metadata or {}
        strict_patterns = bool(metadata.get("strict_patterns", True))
        mode = str(metadata.get("mode", "any")).lower()

        patterns = metadata.get("valid_patterns")
        if patterns is None:
            patterns = [part.strip() for part in expected_answer.split("||") if part.strip()]
        if not patterns:
            return OracleEvaluation(
                is_correct=False,
                score=0.0,
                error_type="invalid_oracle_config",
                explanation="No regex patterns provided.",
                details={"pattern": None, "matched": False, "extracted_groups": []},
            )

        total_patterns = len(patterns)
        matches, invalid_patterns = _search_patterns([str(pattern) for pattern in patterns], actual_answer or "", metadata)
        matched_count = len(matches)

        score = matched_count / total_patterns if total_patterns else 0.0
        base_correct = matched_count == total_patterns if mode == "all" else matched_count > 0
        is_correct = base_correct and (not invalid_patterns or not strict_patterns)
        if invalid_patterns and strict_patterns:
            error_type = "invalid_regex_pattern"
        elif is_correct:
            error_type = None
        else:
            error_type = "wrong_answer"

        explanation = f"Matched {matched_count}/{total_patterns} regex patterns."
        if invalid_patterns:
            explanation += f" {_name_invalid(invalid_patterns)}"

        return OracleEvaluation(
            is_correct=is_correct,
            score=score,
            error_type=error_type,
            explanation=explanation,
            details={
                "pattern": patterns[0] if len(patterns) == 1 else patterns,
                "matched": bool(matched_count),
                "matched_count": matched_count,
                "total_patterns": total_patterns,
                "mode": mode,
                "invalid_patterns": list(invalid_patterns),
                "matched_patterns": [pattern for pattern, _ in matches],
                "extracted_groups": {pattern: [str(group) for group in match.groups()] for pattern, match in matches if match.groups()},
            },
        )


class KeywordMatchOracle(BaseOracle):
    def evaluate(
        self,
        expected_answer: str,
        actual_answer: str | None,
        metadata: dict[str, Any] | None = None,
    ) -> OracleEvaluation:
        metadata = metadata or {}
        raw_keywords = metadata.get("keywords")
        if not raw_keywords:
            raw_keywords = [keyword.strip() for keyword in expected_answer.replace("||", ",").split(",") if keyword.strip()]
        keywords = [normalize_answer(str(keyword)) for keyword in raw_keywords if str(keyword).strip()]

        if not keywords or "" in keywords:
            return OracleEvaluation(
                is_correct=False,
                score=0.0,
                error_type="invalid_oracle_config",
                explanation="Provide keywords that contain a letter or a digit.",
                details={
                    "required_keywords": [],
                    "found_keywords": [],
                    "missing_keywords": [],
                    "coverage": 0.0,
                    "threshold": 1.0,
                },
            )

        found_keywords = [keyword for keyword in keywords if _has_keyword(keyword, actual_answer)]
        missing_keywords = [keyword for keyword in keywords if keyword not in found_keywords]
        coverage = len(found_keywords) / len(keywords)
        mode = str(metadata.get("mode", "all")).lower()
        threshold = float(metadata.get("threshold", 1.0 if mode == "all" else 0.01))

        if mode == "all":
            is_correct = coverage >= threshold and len(missing_keywords) == 0
        else:
            is_correct = coverage >= threshold and len(found_keywords) > 0

        return OracleEvaluation(
            is_correct=is_correct,
            score=coverage,
            error_type=None if is_correct else "wrong_answer",
            explanation=f"Matched {len(found_keywords)}/{len(keywords)} keywords.",
            details={
                "required_keywords": keywords,
                "found_keywords": found_keywords,
                "missing_keywords": missing_keywords,
                "coverage": coverage,
                "threshold": threshold,
                "mode": mode,
            },
        )


class NumericToleranceOracle(BaseOracle):
    def evaluate(
        self,
        expected_answer: str,
        actual_answer: str | None,
        metadata: dict[str, Any] | None = None,
    ) -> OracleEvaluation:
        metadata = metadata or {}
        tolerance = float(metadata.get("tolerance", 0.0))
        decimal_comma = bool(metadata.get("decimal_comma", False))

        expected_candidates = _extract_valid_answers(expected_answer, metadata)
        expected_values = [parsed for parsed in (_parse_number(candidate, decimal_comma) for candidate in expected_candidates) if parsed is not None]
        if not expected_values:
            return OracleEvaluation(
                is_correct=False,
                score=0.0,
                error_type="invalid_oracle_config",
                explanation=f"numeric_tolerance needs a number as the expected answer, not {expected_answer!r}.",
                details={"expected_value": [], "tolerance": tolerance},
            )

        actual_value = _parse_number(actual_answer or "", decimal_comma)
        if actual_value is None:
            return OracleEvaluation(
                is_correct=False,
                score=0.0,
                error_type="numeric_parse_error",
                explanation="No number in the answer.",
                details={
                    "expected_value": expected_values,
                    "actual_value": actual_value,
                    "absolute_difference": None,
                    "tolerance": tolerance,
                },
            )

        if metadata.get("strict_output") and _parse_bare_number(actual_answer or "", decimal_comma) is None:
            # "Output ONLY the number": extra text is a format failure, and one number out of
            # free text says little about the model's arithmetic.
            return OracleEvaluation(
                is_correct=False,
                score=0.0,
                error_type="format_violation",
                explanation=f"strict_output requires only a number; the answer contains other text "
                            f"(last number found: {actual_value:g}).",
                details={
                    "expected_value": expected_values,
                    "actual_value": actual_value,
                    "absolute_difference": None,
                    "tolerance": tolerance,
                    "strict_output": True,
                },
            )

        closest_expected = min(expected_values, key=lambda value: abs(value - actual_value))
        difference = abs(closest_expected - actual_value)
        is_correct = difference <= tolerance
        if is_correct:
            score = 1.0
        else:
            denominator = max(max(abs(expected_value) for expected_value in expected_values), 1.0)
            score = max(0.0, 1.0 - (difference / denominator))

        return OracleEvaluation(
            is_correct=is_correct,
            score=score,
            error_type=None if is_correct else "wrong_answer",
            explanation=f"Read {actual_value:g}, expected {closest_expected:g} (difference {difference:g}, tolerance {tolerance:g})." + (
                "" if is_correct or not any(abs(number - closest_expected) <= tolerance for number in _numbers(actual_answer or "", decimal_comma))
                else " The expected number is elsewhere in the answer: see whether the last number is the right one to read."),
            details={
                "expected_value": closest_expected,
                "all_expected_values": expected_values,
                "actual_value": actual_value,
                "absolute_difference": difference,
                "tolerance": tolerance,
            },
        )


class JsonSchemaOracle(BaseOracle):
    def evaluate(
        self,
        expected_answer: str,
        actual_answer: str | None,
        metadata: dict[str, Any] | None = None,
    ) -> OracleEvaluation:
        metadata = metadata or {}
        try:
            schema = _get_schema(expected_answer=expected_answer, metadata=metadata)
        except ValueError as exc:
            return OracleEvaluation(
                is_correct=False,
                score=0.0,
                error_type="invalid_oracle_config",
                explanation=str(exc),
                details={
                    "parse_success": False,
                    "schema_valid": False,
                    "missing_fields": [],
                    "extra_fields": [],
                    "parse_error": str(exc),
                },
            )

        try:
            candidate_json = json.loads(_json_text(actual_answer or "", bool(metadata.get("strict_output"))))
        except json.JSONDecodeError as exc:
            return OracleEvaluation(
                is_correct=False,
                score=0.0,
                error_type="json_parse_error",
                explanation=f"Invalid JSON output: {exc.msg}",
                details={
                    "parse_success": False,
                    "schema_valid": False,
                    "missing_fields": [],
                    "extra_fields": [],
                    "parse_error": str(exc),
                },
            )

        required_fields = _required_fields(schema)
        if isinstance(candidate_json, dict):
            keys = set(candidate_json.keys())
            missing_fields = sorted(required_fields - keys)
            extra_fields = sorted(keys - schema.get("properties", {}).keys()) if isinstance(schema.get("properties"), dict) else []
        else:
            missing_fields = sorted(required_fields)
            extra_fields = []

        try:
            validator = extend(validator_for(schema), {"pattern": _schema_pattern})
            validate(instance=candidate_json, schema=schema, cls=validator, registry=SPECIFICATIONS)  # never fetches a remote $ref
        except (JsonSchemaDefinitionError, Unresolvable, TimeoutError, regex.error) as exc:
            return OracleEvaluation(
                is_correct=False,
                score=0.0,
                error_type="invalid_oracle_config",
                explanation=f"The case's JSON schema is invalid: {getattr(exc, 'message', exc)}",
                details={"parse_success": True, "schema_valid": None, "missing_fields": missing_fields,
                         "extra_fields": extra_fields, "parse_error": None},
            )
        except JsonSchemaValidationError as exc:
            return OracleEvaluation(
                is_correct=False,
                score=0.0,
                error_type="json_schema_validation_error",
                explanation=f"Schema validation failed: {exc.message}",
                details={
                    "parse_success": True,
                    "schema_valid": False,
                    "missing_fields": missing_fields,
                    "extra_fields": extra_fields,
                    "parse_error": None,
                },
            )

        return OracleEvaluation(
            is_correct=True,
            score=1.0,
            error_type=None,
            explanation="JSON output matches schema.",
            details={
                "parse_success": True,
                "schema_valid": True,
                "missing_fields": missing_fields,
                "extra_fields": extra_fields,
                "parse_error": None,
            },
        )


class WordOverlapOracle(BaseOracle):
    """Word overlap similarity using Jaccard token overlap."""

    def evaluate(
        self,
        expected_answer: str,
        actual_answer: str | None,
        metadata: dict[str, Any] | None = None,
    ) -> OracleEvaluation:
        metadata = metadata or {}
        threshold = float(metadata.get("similarity_threshold", DEFAULT_SIMILARITY_THRESHOLD))
        actual_normalized = normalize_answer(actual_answer)
        candidates = _extract_valid_answers(expected_answer, metadata)
        normalized_candidates = [normalize_answer(candidate) for candidate in candidates if normalize_answer(candidate)]
        if not normalized_candidates:
            return OracleEvaluation(
                is_correct=False,
                score=0.0,
                error_type="invalid_oracle_config",
                explanation="No expected answers provided.",
                details={"similarity_threshold": threshold, "candidate_count": 0},
            )

        best_score = max(_token_overlap_score(candidate, actual_normalized) for candidate in normalized_candidates)
        is_correct = best_score >= threshold
        return OracleEvaluation(
            is_correct=is_correct,
            score=best_score,
            error_type=None if is_correct else "wrong_answer",
            explanation=(
                "Word overlap similarity based on Jaccard token overlap. "
                f"score={best_score:.3f}, threshold={threshold:.3f}"
            ),
            details={
                "similarity_threshold": threshold,
                "best_similarity": best_score,
                "comparison_type": "word_overlap",
                "expected_candidates": normalized_candidates,
                "actual_normalized": actual_normalized,
            },
        )


SemanticSimilarityOracle = WordOverlapOracle


class CompositeRuleOracle(BaseOracle):
    """Composite validator combining keyword and regex rules."""

    def evaluate(
        self,
        expected_answer: str,
        actual_answer: str | None,
        metadata: dict[str, Any] | None = None,
    ) -> OracleEvaluation:
        metadata = metadata or {}
        actual_text = actual_answer or ""

        must_contain = [normalize_answer(value) for value in metadata.get("must_contain", []) if value.strip()]
        forbidden_keywords = [normalize_answer(value) for value in metadata.get("forbidden_keywords", []) if value.strip()]
        regex_constraints = [str(pattern).strip() for pattern in metadata.get("regex_constraints", []) if str(pattern).strip()]

        if not must_contain and expected_answer.strip():
            must_contain = [normalize_answer(part) for part in expected_answer.split("||") if part.strip()]

        if "" in must_contain + forbidden_keywords:
            return OracleEvaluation(
                is_correct=False,
                score=0.0,
                error_type="invalid_oracle_config",
                explanation="must_contain and forbidden_keywords need a letter or a digit; use regex_constraints for symbols.",
                details={"must_contain": must_contain, "forbidden_keywords": forbidden_keywords},
            )

        must_hits = [keyword for keyword in must_contain if _has_keyword(keyword, actual_text)]
        must_misses = [keyword for keyword in must_contain if keyword not in must_hits]
        forbidden_hits = [keyword for keyword in forbidden_keywords if _has_keyword(keyword, actual_text)]

        matches, invalid_patterns = _search_patterns(regex_constraints, actual_text, metadata)
        regex_hits = len(matches)

        must_score = (len(must_hits) / len(must_contain)) if must_contain else 1.0
        forbidden_score = (
            max(0.0, 1.0 - (len(forbidden_hits) / len(forbidden_keywords)))
            if forbidden_keywords
            else 1.0
        )
        regex_score = (regex_hits / len(regex_constraints)) if regex_constraints else 1.0

        score = (must_score + forbidden_score + regex_score) / 3
        is_correct = (
            must_score == 1.0
            and forbidden_score == 1.0
            and regex_score == 1.0
            and not invalid_patterns
        )
        error_type = "invalid_regex_pattern" if invalid_patterns else (None if is_correct else "wrong_answer")

        explanation = (
            f"must={len(must_hits)}/{len(must_contain) if must_contain else 0}, "
            f"forbidden_hits={len(forbidden_hits)}, "
            f"regex={regex_hits}/{len(regex_constraints) if regex_constraints else 0}"
        )
        if invalid_patterns:
            explanation += f", {_name_invalid(invalid_patterns)}"

        return OracleEvaluation(
            is_correct=is_correct,
            score=score,
            error_type=error_type,
            explanation=explanation,
            details={
                "must_contain": must_contain,
                "must_hits": must_hits,
                "must_misses": must_misses,
                "forbidden_keywords": forbidden_keywords,
                "forbidden_hits": forbidden_hits,
                "regex_constraints": regex_constraints,
                "regex_hits": [pattern for pattern, _ in matches],
                "invalid_patterns": list(invalid_patterns),
            },
        )


class OracleFactory:
    _registry: dict[str, type[BaseOracle]] = {
        "exact_match": ExactMatchOracle,
        "regex_match": RegexMatchOracle,
        "keyword_match": KeywordMatchOracle,
        "numeric_tolerance": NumericToleranceOracle,
        "json_schema": JsonSchemaOracle,
        "word_overlap": WordOverlapOracle,
        "composite_rule": CompositeRuleOracle,
    }
    _aliases: dict[str, str] = {
        "semantic_similarity": "word_overlap",
        "semantic_match": "word_overlap",
    }

    @classmethod
    def create(cls, oracle_type: str) -> BaseOracle:
        normalized_type = oracle_type.strip().lower()
        normalized_type = cls._aliases.get(normalized_type, normalized_type)
        if normalized_type not in cls._registry:
            available = ", ".join(sorted(cls._registry.keys()))
            raise ValueError(f"Unsupported oracle_type '{oracle_type}'. Available: {available}")
        return cls._registry[normalized_type]()


def evaluate_with_oracle(
    oracle_type: str,
    expected_answer: str,
    actual_answer: str | None,
    metadata: dict[str, Any] | None = None,
) -> OracleEvaluation:
    oracle = OracleFactory.create(oracle_type)
    return oracle.evaluate(expected_answer=expected_answer, actual_answer=actual_answer, metadata=metadata)


_NUMBER = re.compile(r"(?:(?<!\w)-)?(?:\d{1,3}(?:[, \u00a0\u202f]\d{3})+(?!\d|,\d)|\d+)(?:\.\d+)?")
_NUMBER_DECIMAL_COMMA = re.compile(r"(?:(?<!\w)-)?(?:\d{1,3}(?:[ .\u00a0\u202f]\d{3})+(?!\d)|\d+)(?:[.,]\d+)?")
_DIGIT_GROUP = re.compile(r"(?<=\d)[, \u00a0\u202f](?=\d{3}(?!\d))")


# Marks such as [1], [1#4], [1, 2], [^3^], [doc1] and 【1†source】 name a source, not a result.
_CITATION = re.compile(r"\[(?:\^?\d+(?:[#:, ]+\d+)*\^?|doc\d+)\]|\u3010[^\u3011]*\u3011")


def _parse_bare_number(value: str, decimal_comma: bool = False) -> float | None:
    if decimal_comma:
        return _numbers(value, True)[0] if _NUMBER_DECIMAL_COMMA.fullmatch(value.strip().replace("\u2212", "-")) else None
    try:
        return float(value.strip())
    except ValueError:
        return None


def _parse_number(value: str, decimal_comma: bool = False) -> float | None:
    """The whole text as a number, else the last number in it: models show their work first."""
    bare = _parse_bare_number(value, decimal_comma)
    numbers = _numbers(_CITATION.sub(" ", value), decimal_comma) or _numbers(value, decimal_comma)
    return bare if bare is not None else next(reversed(numbers), None)


def _numbers(text: str, decimal_comma: bool = False) -> list[float]:
    """Numbers in reading order; the hyphen in "10-12" or "ORD-7" is not a sign."""
    text = text.replace("\u2212", "-")
    if not decimal_comma:
        return [float(_DIGIT_GROUP.sub("", match)) for match in _NUMBER.findall(text)]
    grouping = re.compile(r"[ .\u00a0\u202f](?=\d{3}(?!\d))")
    return [float(grouping.sub("", match).replace(",", ".")) for match in _NUMBER_DECIMAL_COMMA.findall(text)]


def _extract_valid_answers(expected_answer: str, metadata: dict[str, Any]) -> list[str]:
    candidates = metadata.get("valid_answers")
    if candidates is None:
        candidates = [part.strip() for part in expected_answer.split("||") if part.strip()]
    elif isinstance(candidates, str):
        candidates = [part.strip() for part in candidates.split("||") if part.strip()]
    elif isinstance(candidates, (list, tuple, set)):
        candidates = [str(value).strip() for value in candidates if str(value).strip()]
    else:
        candidates = [expected_answer]

    return list(candidates) if candidates else [expected_answer]


def _token_overlap_score(expected: str, actual: str) -> float:
    expected_tokens = set(expected.split())
    actual_tokens = set(actual.split())
    if not expected_tokens and not actual_tokens:
        return 1.0
    if not expected_tokens or not actual_tokens:
        return 0.0
    return len(expected_tokens.intersection(actual_tokens)) / len(expected_tokens.union(actual_tokens))


def _has_keyword(keyword: str, answer: str | None) -> bool:
    """Endings may follow ("refus" finds "refused"), but "ip" is not found in "description"; 7900, "7,900" and "7 900" are the same."""
    joined = normalize_answer(_DIGIT_GROUP.sub("", answer or ""))
    return f" {keyword}" in f" {normalize_answer(answer)}" or f" {_DIGIT_GROUP.sub('', keyword)}" in f" {joined}"


def _contains_normalized_phrase(text: str, phrase: str) -> bool:
    if not text or not phrase:
        return False
    if text == phrase:
        return True
    text_tokens = text.split()
    phrase_tokens = phrase.split()
    phrase_len = len(phrase_tokens)
    if phrase_len == 0 or phrase_len > len(text_tokens):
        return False
    for index in range(len(text_tokens) - phrase_len + 1):
        if text_tokens[index : index + phrase_len] == phrase_tokens:
            return True
    return False


def _json_text(answer: str, strict_output: bool) -> str:
    """The content of an answer that is only one Markdown code block; anything else unchanged."""
    block = None if strict_output else re.fullmatch(r"\s*```(?:json)?\s*\n(.*)\n\s*```\s*", answer, re.DOTALL | re.IGNORECASE)
    return block.group(1) if block else answer


def _get_schema(expected_answer: str, metadata: dict[str, Any]) -> dict[str, Any]:
    schema = metadata.get("schema")
    if isinstance(schema, dict):
        return schema
    if isinstance(schema, str):
        try:
            parsed = json.loads(schema)
        except json.JSONDecodeError as exc:
            raise ValueError("metadata['schema'] must contain valid JSON") from exc
        if not isinstance(parsed, dict):
            raise ValueError("metadata['schema'] must decode to a JSON object")
        return parsed

    try:
        parsed_expected = json.loads(expected_answer)
    except json.JSONDecodeError as exc:
        raise ValueError(
            "For json_schema oracle, provide schema in metadata['schema'] or expected_answer JSON"
        ) from exc
    if not isinstance(parsed_expected, dict):
        raise ValueError("Expected schema must be a JSON object")
    return parsed_expected


def _required_fields(schema: dict[str, Any]) -> set[str]:
    raw_required = schema.get("required")
    if not isinstance(raw_required, list):
        return set()
    return {str(field) for field in raw_required}
