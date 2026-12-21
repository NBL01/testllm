"""Run metrics computed from stored attempts.

Attempt-level counts (pass rate, failure types, category and oracle pass rates) count every
attempt; pass@k and pass^k count unique cases. The pass-rate interval treats cases as the unit:
a t-interval over per-case pass fractions when every case has k >= 2 repeats (Wilson over cases
if that collapses), Wilson over attempts when k = 1. Nothing here is a composite score: each
number answers one question and is shown with its denominator.
"""

from collections import Counter, defaultdict
from math import ceil, sqrt
from statistics import mean, stdev

from pydantic import BaseModel, Field

from llm_reliability_analytics.models.domain import CategoryLevelReport, TestResult


Z_95 = 1.959963984540054
# Ponytail: 95% only; use scipy.stats.t.ppf if scipy ever becomes a dependency.
_T_95 = (12.706, 4.303, 3.182, 2.776, 2.571, 2.447, 2.365, 2.306, 2.262, 2.228, 2.201, 2.179, 2.160, 2.145, 2.131,
         2.120, 2.110, 2.101, 2.093, 2.086, 2.080, 2.074, 2.069, 2.064, 2.060, 2.056, 2.052, 2.048, 2.045, 2.042)


def t_critical_95(df: int) -> float:
    return _T_95[df - 1] if df <= 30 else Z_95 + (Z_95**3 + Z_95) / (4 * df)


def wilson_interval(
    successes: int,
    total: int,
    z: float = Z_95,
) -> tuple[float | None, float | None]:
    """Two-sided Wilson score confidence interval (95% by default) for a binomial proportion."""
    if total <= 0:
        return None, None
    if successes < 0 or successes > total:
        raise ValueError("successes must be between 0 and total.")
    p = successes / total
    z2 = z * z
    denom = 1.0 + z2 / total
    center = (p + z2 / (2.0 * total)) / denom
    margin = (z * sqrt((p * (1.0 - p)) / total + z2 / (4.0 * total * total))) / denom
    low = 0.0 if successes == 0 else max(0.0, center - margin)
    high = 1.0 if successes == total else min(1.0, center + margin)
    return low, high


def _case_interval(outcomes: dict[str, list[bool]], k: int | None) -> tuple[float | None, float | None]:
    """95% interval for the pass rate with cases as the unit (None when k differs across cases)."""
    if k is None:
        return None, None
    if k == 1:
        return wilson_interval(sum(case[0] for case in outcomes.values()), len(outcomes))
    fractions = [sum(case) / k for case in outcomes.values()]
    n = len(fractions)
    spread = stdev(fractions) if n > 1 else 0.0
    if spread == 0:
        return wilson_interval(round(sum(fractions)), n)
    df = n - 1
    margin = t_critical_95(df) * spread / sqrt(n)
    center = mean(fractions)
    return max(0.0, center - margin), min(1.0, center + margin)


class FlakyCase(BaseModel):
    """A case that passed some repeats and failed others in one run."""

    test_case_id: str
    category: str
    passed: int = Field(ge=1)
    attempts: int = Field(ge=2)
    flip_rate: float = Field(gt=0.0, le=1.0, description="Chance that two of the case's attempts disagree.")


class ReliabilityReport(BaseModel):
    run_id: str = "unknown-run"
    dataset_version: str = "v1"
    total_test_cases: int = Field(ge=0, description="Attempts (cases x repeats).")
    unique_test_cases: int = Field(default=0, ge=0)
    passed: int = Field(ge=0)
    failed: int = Field(ge=0)
    accuracy: float = Field(ge=0.0, le=1.0, description="Pass rate over attempts.")
    pass_rate_ci_low: float | None = Field(default=None, ge=0.0, le=1.0, description="95% interval, cases as the unit.")
    pass_rate_ci_high: float | None = Field(default=None, ge=0.0, le=1.0, description="95% interval, cases as the unit.")
    # None means "not measurable", never zero.
    repeat_k: int | None = Field(default=None, ge=2)
    pass_at_k: float | None = Field(default=None, ge=0.0, le=1.0)
    pass_hat_k: float | None = Field(default=None, ge=0.0, le=1.0)
    schema_case_count: int = Field(default=0, ge=0)
    schema_attempt_count: int = Field(default=0, ge=0)
    schema_pass_rate: float | None = Field(default=None, ge=0.0, le=1.0)
    average_latency_ms: float = Field(default=0.0, ge=0.0)
    p50_latency_ms: float = Field(default=0.0, ge=0.0)
    p95_latency_ms: float = Field(default=0.0, ge=0.0)
    latency_sources: dict[str, int] = Field(default_factory=dict)
    category_reports: list[CategoryLevelReport] = Field(default_factory=list)
    oracle_type_pass_rate: dict[str, float] = Field(default_factory=dict)
    error_distribution: dict[str, int] = Field(default_factory=dict)
    flaky_cases: list[FlakyCase] = Field(default_factory=list)
    measurement_notes: list[str] = Field(default_factory=list)


def compute_reliability_report(
    results: list[TestResult],
    run_id: str | None = None,
    dataset_version: str | None = None,
) -> ReliabilityReport:
    resolved_run_id = run_id or (results[0].run_id if results else "unknown-run")
    resolved_dataset_version = dataset_version or (results[0].dataset_version if results else "v1") or "v1"
    if not results:
        return ReliabilityReport(run_id=resolved_run_id, dataset_version=resolved_dataset_version,
                                 total_test_cases=0, passed=0, failed=0, accuracy=0.0,
                                 measurement_notes=["No attempts were recorded for this run."])

    total = len(results)
    passed = sum(1 for result in results if result.is_correct)
    outcomes = _group_outcomes(results)
    k = _uniform_k(outcomes)
    pass_rate_ci_low, pass_rate_ci_high = _case_interval(outcomes, k)
    schema_results = [result for result in results if result.oracle_type == "json_schema"]
    latencies = [result.latency_ms for result in results]
    repeat_k, pass_at_k, pass_hat_k = _compute_pass_k(outcomes, k)
    latency_sources = dict(sorted(Counter(result.latency_source or "unknown" for result in results).items()))
    return ReliabilityReport(
        run_id=resolved_run_id,
        dataset_version=resolved_dataset_version,
        total_test_cases=total,
        unique_test_cases=len({result.test_case_id for result in results}),
        passed=passed,
        failed=total - passed,
        accuracy=passed / total,
        pass_rate_ci_low=pass_rate_ci_low,
        pass_rate_ci_high=pass_rate_ci_high,
        repeat_k=repeat_k,
        pass_at_k=pass_at_k,
        pass_hat_k=pass_hat_k,
        schema_case_count=len({result.test_case_id for result in schema_results}),
        schema_attempt_count=len(schema_results),
        schema_pass_rate=(sum(result.is_correct for result in schema_results) / len(schema_results)) if schema_results else None,
        average_latency_ms=sum(latencies) / total,
        p50_latency_ms=_nearest_rank(latencies, 0.50),
        p95_latency_ms=_nearest_rank(latencies, 0.95),
        latency_sources=latency_sources,
        category_reports=_compute_category_reports(results),
        oracle_type_pass_rate=_pass_rates(results, lambda result: result.oracle_type or "unknown"),
        error_distribution=dict(Counter(result.error_type for result in results if result.error_type)),
        flaky_cases=_flaky_cases(results, outcomes),
        measurement_notes=_measurement_notes(repeat_k, pass_rate_ci_low is None, bool(schema_results), latency_sources),
    )


def _measurement_notes(repeat_k: int | None, ci_missing: bool, has_schema: bool, latency_sources: dict[str, int]) -> list[str]:
    notes = ["Pass rate, failure types and category rates count attempts; pass@k and pass^k count unique cases."]
    if repeat_k is None:
        notes.append("pass@k and pass^k need the same number of attempts (2 or more) for every case.")
    if ci_missing:
        notes.append("The pass-rate interval needs the same number of attempts for every case.")
    elif repeat_k is not None:
        notes.append("The pass-rate interval treats cases as the unit (per-case pass fractions).")
    if not has_schema:
        notes.append("No json_schema cases: the schema-only pass rate is not measured.")
    if "mock_simulated" in latency_sources:
        notes.append("Mock latency is simulated, not real model performance.")
    return notes


def _compute_category_reports(results: list[TestResult]) -> list[CategoryLevelReport]:
    grouped: dict[str, list[TestResult]] = defaultdict(list)
    for result in results:
        grouped[result.category or "unknown"].append(result)
    reports = []
    for category, rows in sorted(grouped.items()):
        passed = sum(1 for result in rows if result.is_correct)
        reports.append(CategoryLevelReport(
            category=category, total_test_cases=len(rows), passed=passed, failed=len(rows) - passed,
            accuracy=passed / len(rows), average_latency_ms=sum(result.latency_ms for result in rows) / len(rows),
        ))
    return reports


def _pass_rates(results: list[TestResult], key) -> dict[str, float]:
    grouped: dict[str, list[bool]] = defaultdict(list)
    for result in results:
        grouped[key(result)].append(result.is_correct)
    return {name: sum(outcomes) / len(outcomes) for name, outcomes in sorted(grouped.items())}


def _nearest_rank(values: list[float], quantile: float) -> float:
    if not values:
        return 0.0
    sorted_values = sorted(values)
    return float(sorted_values[max(1, ceil(quantile * len(sorted_values))) - 1])


def _group_outcomes(results: list[TestResult]) -> dict[str, list[bool]]:
    outcomes: dict[str, list[bool]] = defaultdict(list)
    for result in results:
        outcomes[result.test_case_id].append(result.is_correct)
    return outcomes


def _flaky_cases(results: list[TestResult], outcomes: dict[str, list[bool]]) -> list[FlakyCase]:
    categories = {result.test_case_id: result.category or "unknown" for result in results}
    flaky = []
    for case_id, case in outcomes.items():
        passed, attempts = sum(case), len(case)
        if 0 < passed < attempts:
            flaky.append(FlakyCase(test_case_id=case_id, category=categories[case_id], passed=passed, attempts=attempts,
                                   flip_rate=2 * passed * (attempts - passed) / (attempts * (attempts - 1))))
    return sorted(flaky, key=lambda item: (-item.flip_rate, item.test_case_id))


def _uniform_k(outcomes: dict[str, list[bool]]) -> int | None:
    """Attempts per case when every case has the same count, else None."""
    attempt_counts = {len(case) for case in outcomes.values()}
    return attempt_counts.pop() if len(attempt_counts) == 1 else None


def _compute_pass_k(outcomes: dict[str, list[bool]], k: int | None) -> tuple[int | None, float | None, float | None]:
    """pass@k (any of k attempts passes) and pass^k (all k pass) over unique cases.

    Only defined when every case has the same k >= 2 attempts; partial or single-attempt
    runs return None rather than mixing different k values.
    """
    if k is None or k < 2:
        return None, None, None
    cases = len(outcomes)
    return k, sum(any(case) for case in outcomes.values()) / cases, sum(all(case) for case in outcomes.values()) / cases
