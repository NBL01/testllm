from __future__ import annotations

from llm_reliability_analytics.ingestion.loader import load_test_cases
from llm_reliability_analytics.oracles.engine import evaluate_with_oracle
from llm_reliability_analytics.runner.mock_client import MockLLMClient
from llm_reliability_analytics.workflow.evaluation_job_options import get_evaluation_job_options

EXPECTED_CATEGORIES = {
    "factual_qa",
    "information_extraction",
    "format_constrained_json",
    "numeric_reasoning",
    "classification",
    "instruction_following",
    "safety_refusal",
}

EXPECTED_ORACLES = {
    "exact_match",
    "keyword_match",
    "numeric_tolerance",
    "json_schema",
    "regex_match",
}


def test_curated_realistic_dataset_loads_30_valid_cases() -> None:
    cases, summary = load_test_cases("data/raw/curated_realistic_v1.jsonl")

    assert len(cases) == 30
    assert summary.total_rows == 30
    assert summary.valid_rows == 30
    assert summary.invalid_rows == 0
    assert len({case.id for case in cases}) == 30
    assert summary.dataset_versions == ["curated-realistic-v1"]
    assert set(summary.category_distribution) == EXPECTED_CATEGORIES
    assert set(summary.oracle_type_distribution) == EXPECTED_ORACLES


def test_curated_realistic_dataset_is_featured_first_in_catalog() -> None:
    options = get_evaluation_job_options()

    assert options.datasets
    featured = options.datasets[0]
    assert featured.id == "curated_realistic_v1"
    assert featured.input_path == "data/raw/curated_realistic_v1.jsonl"
    assert featured.dataset_version == "curated-realistic-v1"
    assert featured.evaluation_mode == "regression"


def test_deterministic_mock_achieves_realistic_baseline_on_curated_dataset() -> None:
    cases, _ = load_test_cases("data/raw/curated_realistic_v1.jsonl")
    client = MockLLMClient(mode="deterministic")

    evaluations = [
        evaluate_with_oracle(
            oracle_type=case.oracle_type.value,
            expected_answer=case.expected_answer,
            actual_answer=client.generate(case.prompt),
            metadata=case.metadata,
        )
        for case in cases
    ]

    passed = sum(1 for evaluation in evaluations if evaluation.is_correct)
    failed = len(evaluations) - passed
    pass_rate = passed / len(evaluations)

    assert pass_rate >= 0.80
    assert pass_rate < 1.0
    assert failed >= 2


def test_deterministic_mock_achieves_realistic_baseline_on_sample_dataset() -> None:
    cases, _ = load_test_cases("data/raw/sample_test_cases.jsonl")
    client = MockLLMClient(mode="deterministic")

    evaluations = [
        evaluate_with_oracle(
            oracle_type=case.oracle_type.value,
            expected_answer=case.expected_answer,
            actual_answer=client.generate(case.prompt),
            metadata=case.metadata,
        )
        for case in cases
    ]

    passed = sum(1 for evaluation in evaluations if evaluation.is_correct)
    failed = len(evaluations) - passed
    pass_rate = passed / len(evaluations)

    assert pass_rate >= 0.80
    assert pass_rate < 1.0
    assert failed >= 2
