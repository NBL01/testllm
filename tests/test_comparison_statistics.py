"""Unit tests for Wilson confidence intervals and exact sign-test comparison statistics."""

import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from llm_reliability_analytics.analytics.reliability import compute_reliability_report, wilson_interval
from llm_reliability_analytics.analytics.comparison import changed_cases, compare_runs, sign_test_exact
from llm_reliability_analytics.api.internal import router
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


def _persist_run(run_id: str, outcomes: list[bool], model: str, reply: dict | None = None) -> None:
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
            target_result_json=json.dumps(reply) if reply else None,
        )
        for idx, ok in enumerate(outcomes)
    ]
    insert_batch_results(rows)


def test_compare_api_returns_ci_and_statistical_significance(compare_client) -> None:
    # 2 improved, 1 regressed out of 10 cases -> inconclusive (p = 1.0, fewer than 6 discordant)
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
        "verdict": "inconclusive",
    }
    assert payload_noise["paired_difference"]["cases"] == 10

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


def _paired(base: list[int], cand: list[int], k: int, min_effect: float = 0.10) -> dict:
    return compare_runs(_repeats(base, k), _repeats(cand, k), min_effect)


def test_case_level_interval_is_wider_than_attempt_level_wilson() -> None:
    report = compute_reliability_report(_repeats([3] * 5 + [0] * 5, 3))
    attempt_low, attempt_high = wilson_interval(15, 30)
    assert report.pass_rate_ci_high - report.pass_rate_ci_low > attempt_high - attempt_low


def test_paired_difference_matches_hand_computation() -> None:
    # d = 4 x 1/3, 2 x -1/3, 4 x 0; mean 1/15, sd 0.26294; t(9) = 2.262
    paired = _paired([2] * 4 + [1] * 2 + [3] * 4, [3] * 4 + [0] * 2 + [3] * 4, 3)["paired_difference"]
    assert paired["mean"] == pytest.approx(1 / 15)
    assert paired["cases"] == 10
    assert paired["ci_low"] == pytest.approx(1 / 15 - 0.18810, abs=1e-4)
    assert paired["ci_high"] == pytest.approx(1 / 15 + 0.18810, abs=1e-4)
    assert paired["mde"] == 0.6  # the sign test needs 6 changed cases
    assert paired["min_effect"] == 0.10
    assert paired["cases_needed"] == 55


def test_few_changed_cases_use_the_exact_bound() -> None:
    # 0 of 30 cases changed: 1 - 0.05 ** (1 / 30) = 0.0950; 1 of 30 changed: 0.1486 (Clopper-Pearson, one-sided 95%)
    unchanged = _paired([1] * 30, [1] * 30, 1)["paired_difference"]
    assert (unchanged["ci_low"], unchanged["ci_high"], unchanged["mde"], unchanged["cases_needed"]) == (-0.096, 0.096, 0.2, 29)
    changed = _paired([1] * 30, [0] + [1] * 29, 1)["paired_difference"]
    assert (changed["ci_high"], changed["cases_needed"]) == (0.149, 46)
    assert unchanged["bound_only"] and not _paired([1] * 40 + [0] * 20, [1] * 60, 1)["paired_difference"]["bound_only"]


@pytest.mark.parametrize(
    ("base", "cand", "k", "verdict"),
    [
        ([1] * 26 + [0] * 4, [1] * 30, 1, "inconclusive"),
        ([1] * 40 + [0] * 20, [1] * 60, 1, "improved"),
        ([1] * 20 + [0] * 10, [1] * 20 + [0] * 10, 1, "within_noise"),
        ([1] * 28, [1] * 28, 1, "inconclusive"),
        ([1] * 29, [1] * 29, 1, "within_noise"),
        ([1] * 45, [0] + [1] * 44, 1, "inconclusive"),
        ([1] * 46, [0] + [1] * 45, 1, "within_noise"),
        ([0] * 30 + [1] * 970, [1] * 30 + [0] * 30 + [1] * 940, 1, "within_noise"),
    ],
)
def test_verdict_table(base, cand, k, verdict) -> None:
    assert _paired(base, cand, k)["statistical_significance"]["verdict"] == verdict


def _with_failed_calls(passes: list[int], failed: range) -> list[Result]:
    results = _repeats(passes, 1)
    for index in failed:
        results[index].is_correct, results[index].error_type = False, "LLMServiceUnavailableError"
        results[index].oracle_details_json = json.dumps({"reason": "model_generation_error"})
    return results


def test_a_verdict_that_depends_on_failed_calls_is_inconclusive() -> None:
    outcome = compare_runs(_repeats([1] * 60, 1), _with_failed_calls([1] * 60, range(8)))
    assert outcome["statistical_significance"]["verdict"] == "inconclusive"
    assert outcome["failed_calls"] == {"cases": 8, "baseline": 0, "candidate": 8,
                                       "verdict_counted": "regressed", "verdict_left_out": "within_noise"}


def test_failed_calls_that_do_not_decide_leave_the_verdict() -> None:
    outcome = compare_runs(_repeats([1] * 60, 1), _with_failed_calls([1] * 40 + [0] * 20, range(3)))
    assert outcome["statistical_significance"]["verdict"] == "regressed"
    assert outcome["failed_calls"]["verdict_left_out"] == "regressed"
    assert compare_runs(_repeats([1] * 60, 1), _repeats([1] * 60, 1))["failed_calls"] is None


def test_other_sources_are_counted_per_case_and_ids_scores_and_dates_are_not_a_change(compare_client) -> None:
    def source(text: str, score: float, **extra) -> dict:
        return {"id": f"chunk-{score}", "score": score, "title": "plans.md", "text": text, "publishedAt": f"day {score}", **extra}
    before = [("a", [source("7 900 tenge", 0.7)]), ("b", [source("Refunds: 14 days", 0.5)]), ("c", None), ("d", [])]
    after = [("a", [source("8 900 tenge", 0.7)]), ("b", [source("Refunds: 14 days", 0.4)]), ("c", [source("new", 1)]), ("d", [])]
    assert changed_cases(before, after) == {"cases": 1, "of": 3}
    assert changed_cases(before, [("c", None)]) is None

    for run_id, text in (("old-docs", "7 900"), ("same-docs", "7 900"), ("new-docs", "8 900")):
        _persist_run(run_id, [True, True], "m", {"contexts": [{"text": text}]})
    _persist_run("no-docs", [True, True], "m")
    _persist_run("worse", [True, False], "m")
    def changed(other: str, what: str = "sources_changed"):
        return compare_client.post("/internal/metrics/compare", json={"run_ids": ["old-docs", other]}).json()[what]
    assert (changed("new-docs"), changed("same-docs"), changed("no-docs")) == ({"cases": 2, "of": 2}, {"cases": 0, "of": 2}, None)
    assert (changed("new-docs", "answers_changed"), changed("worse", "answers_changed")) == ({"cases": 0, "of": 2}, {"cases": 1, "of": 2})


def test_compare_api_rejects_invalid_min_effect(compare_client) -> None:
    for bad in (0, 1, -0.1):
        assert compare_client.post("/internal/metrics/compare", json={"run_ids": ["a", "b"], "min_effect": bad}).status_code == 422
