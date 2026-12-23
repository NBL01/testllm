import json
import re
from abc import ABC, abstractmethod
from typing import Any

from jsonschema import SchemaError as JsonSchemaDefinitionError
from jsonschema import ValidationError as JsonSchemaValidationError
from jsonschema import validate
from jsonschema_specifications import REGISTRY as SPECIFICATIONS
from pydantic import BaseModel, Field
from referencing.exceptions import Unresolvable

from llm_reliability_analytics.oracles.normalization import normalize_answer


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
        strict_exact = bool(metadata.get("strict_exact", False))
        allow_substring_match = bool(metadata.get("allow_substring_match", not strict_exact))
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
                    "strict_exact": strict_exact,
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
                    "strict_exact": strict_exact,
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
                    "strict_exact": strict_exact,
                },
            )

        if allow_substring_match:
            contained_candidate = next(
                (
                    candidate
                    for candidate in text_candidates
                    if _contains_normalized_phrase(actual_normalized, candidate)
                ),
                None,
            )
            if contained_candidate is not None and metadata.get("strict_output") and "allow_substring_match" not in metadata:
                # The case demands only the answer; finding it inside a sentence is a format failure.
                return OracleEvaluation(
                    is_correct=False,
                    score=0.0,
                    error_type="format_violation",
                    explanation="strict_output requires only the answer; the expected answer appears inside other text.",
                    details={
                        "expected_normalized": normalized_candidates,
                        "actual_normalized": actual_normalized,
                        "comparison_result": "contains_match_rejected_by_strict_output",
                        "matched_candidate": contained_candidate,
                        "strict_exact": strict_exact,
                        "strict_output": True,
                    },
                )
            if contained_candidate is not None:
                return OracleEvaluation(
                    is_correct=True,
                    score=1.0,
                    error_type=None,
                    explanation="Expected answer found in normalized model output.",
                    details={
                        "expected_normalized": normalized_candidates,
                        "actual_normalized": actual_normalized,
                        "comparison_result": "contains_match",
                        "matched_candidate": contained_candidate,
                        "strict_exact": strict_exact,
                    },
                )

        actual_value = _parse_number(actual_answer or "")
        numeric_candidates = [value for value in (_parse_number(answer) for answer in valid_answers if not any(char.isalpha() for char in answer))
                              if value is not None]
        if actual_value is not None and numeric_candidates:
            closest_expected = min(numeric_candidates, key=lambda value: abs(value - actual_value))
            difference = abs(closest_expected - actual_value)
            if difference <= number_tolerance and metadata.get("strict_output"):
                # Plain numbers were decided above; this number was pulled out of surrounding text.
                return OracleEvaluation(
                    is_correct=False,
                    score=0.0,
                    error_type="format_violation",
                    explanation="strict_output requires only the answer; the expected number appears inside other text.",
                    details={
                        "expected_normalized": normalized_candidates,
                        "actual_normalized": actual_normalized,
                        "comparison_result": "numeric_in_text_rejected_by_strict_output",
                        "actual_value": actual_value,
                        "strict_exact": strict_exact,
                        "strict_output": True,
                    },
                )
            if difference <= number_tolerance and not strict_exact:
                return OracleEvaluation(
                    is_correct=True,
                    score=1.0,
                    error_type=None,
                    explanation="Numeric value matches expected answer within tolerance.",
                    details={
                        "expected_normalized": normalized_candidates,
                        "actual_normalized": actual_normalized,
                        "comparison_result": "numeric_equivalent",
                        "expected_value": closest_expected,
                        "actual_value": actual_value,
                        "absolute_difference": difference,
                        "number_tolerance": number_tolerance,
                        "strict_exact": strict_exact,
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
                "strict_exact": strict_exact,
            },
        )


class RegexMatchOracle(BaseOracle):
    def evaluate(
        self,
        expected_answer: str,
        actual_answer: str | None,
        metadata: dict[str, Any] | None = None,
    ) -> OracleEvaluation:
        metadata = metadata or {}
        flags = re.IGNORECASE if metadata.get("ignore_case", True) else 0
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

        actual_text = actual_answer or ""
        total_patterns = len(patterns)
        matched_count = 0
        invalid_patterns: list[str] = []
        matched_patterns: list[str] = []
        extracted_groups: dict[str, list[str]] = {}

        for pattern in patterns:
            pattern_text = str(pattern)
            try:
                match = re.search(pattern_text, actual_text, flags=flags)
                if match:
                    matched_count += 1
                    matched_patterns.append(pattern_text)
                    if match.groups():
                        extracted_groups[pattern_text] = [str(group) for group in match.groups()]
            except re.error:
                invalid_patterns.append(pattern_text)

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
            explanation += f" invalid_patterns={invalid_patterns}"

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
                "invalid_patterns": invalid_patterns,
                "matched_patterns": matched_patterns,
                "extracted_groups": extracted_groups,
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

        actual_normalized = normalize_answer(actual_answer)
        found_keywords = [keyword for keyword in keywords if _starts_a_word(keyword, actual_normalized)]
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
        actual_value = _parse_number(actual_answer or "", decimal_comma)
        if not expected_values or actual_value is None:
            return OracleEvaluation(
                is_correct=False,
                score=0.0,
                error_type="numeric_parse_error",
                explanation="Could not parse numeric values.",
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
            explanation=f"Absolute difference={difference:.6f} (tolerance={tolerance:.6f}).",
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
            validate(instance=candidate_json, schema=schema, registry=SPECIFICATIONS)  # never fetches a remote $ref
        except (JsonSchemaDefinitionError, Unresolvable) as exc:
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
        threshold = float(metadata.get("similarity_threshold", 0.7))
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
        actual_normalized = normalize_answer(actual_text)
        flags = re.IGNORECASE if metadata.get("ignore_case", True) else 0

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

        must_hits = [keyword for keyword in must_contain if _starts_a_word(keyword, actual_normalized)]
        must_misses = [keyword for keyword in must_contain if keyword not in must_hits]
        forbidden_hits = [keyword for keyword in forbidden_keywords if _starts_a_word(keyword, actual_normalized)]

        regex_hits = 0
        invalid_patterns: list[str] = []
        matched_patterns: list[str] = []
        for pattern in regex_constraints:
            try:
                if re.search(pattern, actual_text, flags=flags):
                    regex_hits += 1
                    matched_patterns.append(pattern)
            except re.error:
                invalid_patterns.append(pattern)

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
            explanation += f", invalid_patterns={invalid_patterns}"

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
                "regex_hits": matched_patterns,
                "invalid_patterns": invalid_patterns,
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


_NUMBER = re.compile(r"(?:(?<!\w)-)?(?:\d{1,3}(?:,\d{3})+(?![\d,])|\d+)(?:\.\d+)?")
_NUMBER_DECIMAL_COMMA = re.compile(r"(?:(?<!\w)-)?(?:\d{1,3}(?:[ .\u00a0\u202f]\d{3})+(?!\d)|\d+)(?:[.,]\d+)?")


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
    return bare if bare is not None else next(reversed(_numbers(value, decimal_comma)), None)


def _numbers(text: str, decimal_comma: bool = False) -> list[float]:
    """Numbers in reading order; the hyphen in "10-12" or "ORD-7" is not a sign."""
    text = text.replace("\u2212", "-")
    if not decimal_comma:
        return [float(match.replace(",", "")) for match in _NUMBER.findall(text)]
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


def _starts_a_word(keyword: str, normalized_text: str) -> bool:
    """Endings may follow ("refus" finds "refused"), but "ip" is not found in "description"."""
    return f" {keyword}" in f" {normalized_text}"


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
