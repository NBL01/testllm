"""Pure model/config recommendation over comparable runs of one frozen dataset."""

from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any

from llm_reliability_analytics.analytics.comparison import compare_runs, rules_out_min_effect
from llm_reliability_analytics.analytics.reliability import compute_reliability_report
from llm_reliability_analytics.models.domain import TestResult

PREVIEW_CASES = 30


def holm_adjust(p_values: list[float]) -> list[float]:
    """Holm step-down adjusted p-values, in the input order."""
    adjusted = [1.0] * len(p_values)
    floor = 0.0
    for rank, index in enumerate(sorted(range(len(p_values)), key=lambda item: p_values[item])):
        floor = max(floor, min(1.0, (len(p_values) - rank) * p_values[index]))
        adjusted[index] = floor
    return adjusted


def _weakest_category(rows: list[TestResult]) -> dict[str, Any] | None:
    """The category with the most cases that failed at least once, and its most common error."""
    cases: dict[str, set[str]] = defaultdict(set)
    failed: dict[str, set[str]] = defaultdict(set)
    errors: dict[str, Counter] = defaultdict(Counter)
    for row in rows:
        category = row.category or "uncategorized"
        cases[category].add(row.test_case_id)
        if not row.is_correct:
            failed[category].add(row.test_case_id)
            errors[category][row.error_type or "wrong_answer"] += 1
    if not failed:
        return None
    worst = max(sorted(failed), key=lambda name: len(failed[name]))
    return {"category": worst, "failed_cases": len(failed[worst]), "cases": len(cases[worst]),
            "error_type": errors[worst].most_common(1)[0][0]}


def recommend(candidates: dict[str, list[TestResult]], alpha: float = 0.05, min_effect: float = 0.10) -> dict[str, Any]:
    """Rank candidates by mean pass rate and say whether the leader is really better.

    `candidates` maps an id to the complete attempts of its run; callers leave out failed runs.
    """
    reports = {key: compute_reliability_report(rows) for key, rows in candidates.items() if rows}
    order = sorted(reports, key=lambda key: (-reports[key].accuracy, -(reports[key].pass_hat_k or 0.0), reports[key].p95_latency_ms))
    cases = max((report.unique_test_cases for report in reports.values()), default=0)
    ranking = [{
        "id": key, "rank": rank, "pass_rate": reports[key].accuracy,
        "ci_low": reports[key].pass_rate_ci_low, "ci_high": reports[key].pass_rate_ci_high,
        "repeat_k": reports[key].repeat_k, "pass_hat_k": reports[key].pass_hat_k,
        "p95_latency_ms": reports[key].p95_latency_ms, "weakest": _weakest_category(candidates[key]),
        "failed_calls": sum(row.call_failed for row in candidates[key]), "difference": None, "adjusted_p": None, "standing": "leader" if rank == 1 else None,
    } for rank, key in enumerate(order, start=1)]

    pairs = [compare_runs(candidates[order[0]], candidates[key], min_effect) for key in order[1:]]
    adjusted = holm_adjust([pair["statistical_significance"]["p_value"] for pair in pairs])
    for row, pair, p_value in zip(ranking[1:], pairs, adjusted):
        significance, failed = pair["statistical_significance"], pair["failed_calls"]
        row["difference"], row["adjusted_p"] = pair["paired_difference"], p_value
        if failed and failed["verdict_counted"] != failed["verdict_left_out"]:
            row["standing"] = "failed_calls"
        elif p_value < alpha and significance["regressed_cases"] > significance["improved_cases"]:
            row["standing"] = "worse"
        elif rules_out_min_effect(pair["paired_difference"]):
            row["standing"] = "similar"
        else:
            row["standing"] = "unresolved"

    standings = [row["standing"] for row in ranking[1:]]
    preview = cases < PREVIEW_CASES
    if not standings or {"unresolved", "failed_calls"} & set(standings):
        verdict = "insufficient_evidence"
    elif set(standings) == {"worse"} and not preview:
        verdict = "clear_winner"
    else:
        verdict = "top_tier"
    return {"verdict": verdict, "preview": preview, "cases": cases, "alpha": alpha, "min_effect": min_effect,
            "top_tier": [row["id"] for row in ranking if row["standing"] in {"leader", "similar"}], "ranking": ranking}
