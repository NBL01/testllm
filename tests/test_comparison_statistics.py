"""Unit tests for Wilson confidence intervals and exact sign-test comparison statistics."""

import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from llm_reliability_analytics.analytics.reliability import compute_reliability_report, wilson_interval
from llm_reliability_analytics.api.internal import sign_test_exact, router
from llm_reliability_analytics.models.domain import TestResult as Result
from llm_reliability_analytics.storage.duckdb_store import create_test_run, insert_batch_results


def test_wilson_interval_handles_zero_total_and_bounds() -> None:
    assert wilson_interval(0, 0) == (None, None)
    assert wilson_interval(0, -5) == (None, None)

    low_zero, high_zero = wilson_interval(0, 10)
    assert low_zero == 0.0
    assert high_zero is not None and 0.25 < high_zero < 0.35

    low_all, high_all = wilson_interval(10, 10)
    assert low_all is not None and 0.65 < low_all < 0.75
    assert high_all == 1.0


def test_wilson_interval_known_proportion_and_validation() -> None:
    low, high = wilson_interval(17, 20)
    assert low == pytest.approx(0.63958, abs=1e-4)
    assert high == pytest.approx(0.94763, abs=1e-4)

    with pytest.raises(ValueError):
        wilson_interval(-1, 10)
    with pytest.raises(ValueError):
        wilson_interval(11, 10)


def test_reliability_report_populates_pass_rate_ci() -> None:
    empty = compute_reliability_report([])
    assert empty.pass_rate_ci_low is None
    assert empty.pass_rate_ci_high is None

    results = [
        Result(
            run_id="r1",
            test_case_id=f"c-{i}",
            category="math",
            actual_answer="4",
            is_correct=i < 17,
            score=1.0 if i < 17 else 0.0,
            latency_ms=10.0,
        )
        for i in range(20)
    ]
    report = compute_reliability_report(results)
    assert report.accuracy == pytest.approx(0.85)
    assert report.pass_rate_ci_low == pytest.approx(0.63958, abs=1e-4)
    assert report.pass_rate_ci_high == pytest.approx(0.94763, abs=1e-4)


def test_sign_test_exact_edge_cases_and_verdicts() -> None:
    none_flipped = sign_test_exact(0, 0)
    assert none_flipped == {
        "method": "sign_test_exact",
        "p_value": 1.0,
        "discordant_pairs": 0,
        "improved_cases": 0,
        "regressed_cases": 0,
        "alpha": 0.05,
        "is_significant": False,
        "verdict": "within_noise",
    }

    noise = sign_test_exact(3, 1)
    assert noise["p_value"] == pytest.approx(0.625)
    assert noise["discordant_pairs"] == 4
    assert noise["is_significant"] is False
    assert noise["verdict"] == "within_noise"

    borderline_noise = sign_test_exact(5, 0)
    assert borderline_noise["p_value"] == pytest.approx(0.0625)
    assert borderline_noise["is_significant"] is False
    assert borderline_noise["verdict"] == "within_noise"

    improved = sign_test_exact(6, 0)
    assert improved["p_value"] == pytest.approx(0.03125)
    assert improved["is_significant"] is True
    assert improved["verdict"] == "improved"

    regressed = sign_test_exact(0, 6)
    assert regressed["p_value"] == pytest.approx(0.03125)
    assert regressed["is_significant"] is True
    assert regressed["verdict"] == "regressed"

    # Large discordant counts must not overflow float conversion.
    large = sign_test_exact(600, 500)
    assert large["discordant_pairs"] == 1100
    assert 0.0 <= large["p_value"] <= 1.0
    assert large["verdict"] == "improved"

    with pytest.raises(ValueError):
        sign_test_exact(-1, 2)


@pytest.fixture
def compare_client(monkeypatch, tmp_path):
    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(tmp_path / "stats.duckdb"))
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        yield client


def _persist_run(run_id: str, outcomes: list[bool], model: str) -> None:
    metadata = {
        "dataset_sha256": "a" * 64,
        "configuration": {"oracle_profile": "default", "timeout_seconds": 30, "seed": 42},
    }
    create_test_run(
        name=run_id,
        run_id=run_id,
        model_name=model,
        provider="mock",
        mode="mock",
        repeat_count=1,
        metadata=metadata,
    )
    rows = [
        Result(
            run_id=run_id,
            test_case_id=f"case-{idx}",
            attempt_index=1,
            category="math",
            test_source="regression",
            oracle_type="exact_match",
            prompt=f"{idx} + 1?",
            expected_answer=str(idx + 1),
            actual_answer=str(idx + 1) if ok else "wrong",
            is_correct=ok,
            score=float(ok),
            latency_ms=10.0,
            latency_source="mock_simulated",
            error_type=None if ok else "wrong_answer",
            oracle_details_json=json.dumps({"input_config": {}}),
        )
        for idx, ok in enumerate(outcomes)
    ]
    insert_batch_results(rows)


def test_compare_api_returns_ci_and_statistical_significance(compare_client) -> None:
    # 2 improved, 1 regressed out of 10 cases -> within_noise (p = 1.0)
    _persist_run("base-noise", [False, False, True, True, True, True, True, True, True, True], "model-a")
    _persist_run("cand-noise", [True, True, False, True, True, True, True, True, True, True], "model-b")

    resp_noise = compare_client.post("/internal/metrics/compare", json={"run_ids": ["base-noise", "cand-noise"]})
    assert resp_noise.status_code == 200, resp_noise.text
    payload_noise = resp_noise.json()

    assert payload_noise["baseline_report"]["pass_rate_ci_low"] == pytest.approx(wilson_interval(8, 10)[0])
    assert payload_noise["baseline_report"]["pass_rate_ci_high"] == pytest.approx(wilson_interval(8, 10)[1])
    assert payload_noise["candidate_report"]["pass_rate_ci_low"] == pytest.approx(wilson_interval(9, 10)[0])
    assert payload_noise["candidate_report"]["pass_rate_ci_high"] == pytest.approx(wilson_interval(9, 10)[1])

    sig_noise = payload_noise["statistical_significance"]
    assert sig_noise == {
        "method": "sign_test_exact",
        "p_value": 1.0,
        "discordant_pairs": 3,
        "improved_cases": 2,
        "regressed_cases": 1,
        "alpha": 0.05,
        "is_significant": False,
        "verdict": "within_noise",
    }

    # 8 improved, 0 regressed -> significant improvement (p = 2 / 256 = 0.0078125)
    _persist_run("base-sig", [False] * 8 + [True, True], "model-a")
    _persist_run("cand-sig", [True] * 10, "model-b")

    resp_sig = compare_client.post("/internal/metrics/compare", json={"run_ids": ["base-sig", "cand-sig"]})
    assert resp_sig.status_code == 200, resp_sig.text
    sig = resp_sig.json()["statistical_significance"]
    assert sig["method"] == "sign_test_exact"
    assert sig["discordant_pairs"] == 8
    assert sig["improved_cases"] == 8
    assert sig["regressed_cases"] == 0
    assert sig["p_value"] == pytest.approx(0.007812, abs=1e-6)
    assert sig["is_significant"] is True
    assert sig["verdict"] == "improved"


def _repeats(passes: list[int], k: int) -> list[Result]:
    return [
        Result(run_id="r", test_case_id=f"c-{i}", attempt_index=a + 1, category="math", actual_answer="x",
               is_correct=a < n_pass, score=float(a < n_pass), latency_ms=1.0)
        for i, n_pass in enumerate(passes) for a in range(k)
    ]


def test_pass_rate_ci_uses_cases_as_unit_for_repeats() -> None:
    # fractions 1, 2/3, 1/3, 1, 1/3 -> mean 0.6667, sd 0.3333; t(4)=2.776; margin = 2.776 * 0.3333 / sqrt(5) = 0.4138
    report = compute_reliability_report(_repeats([3, 2, 1, 3, 1], 3))
    assert report.pass_rate_ci_low == pytest.approx(0.6667 - 0.4138, abs=1e-3)
    assert report.pass_rate_ci_high == pytest.approx(1.0)


def test_pass_rate_ci_falls_back_to_wilson_over_cases_when_no_spread() -> None:
    report = compute_reliability_report(_repeats([3, 3, 3, 3], 3))
    assert (report.pass_rate_ci_low, report.pass_rate_ci_high) == wilson_interval(4, 4)


def test_pass_rate_ci_none_for_mixed_attempt_counts() -> None:
    results = _repeats([2, 2], 2) + [
        Result(run_id="r", test_case_id="c-9", category="math", actual_answer="x", is_correct=True, score=1.0, latency_ms=1.0)
    ]
    report = compute_reliability_report(results)
    assert (report.pass_rate_ci_low, report.pass_rate_ci_high) == (None, None)
    assert any("interval needs the same number" in note for note in report.measurement_notes)


def test_pass_rate_ci_single_attempt_equals_wilson() -> None:
    report = compute_reliability_report(_repeats([1, 1, 0, 1], 1))
    assert (report.pass_rate_ci_low, report.pass_rate_ci_high) == wilson_interval(3, 4)
