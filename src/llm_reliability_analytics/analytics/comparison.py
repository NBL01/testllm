"""Pure run-comparison statistics: eligibility, per-case changes and the exact sign test."""

from __future__ import annotations

import json
import math
import re
from bisect import bisect_left
from collections import defaultdict
from statistics import mean, stdev
from typing import Any

from llm_reliability_analytics.analytics.reliability import Z_95, t_critical_95
from llm_reliability_analytics.models.domain import TestResult


Z_POWER_80 = 0.8416212335729143
MIN_DISCORDANT = 6


def json_object(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return {}
    try:
        parsed = json.loads(str(value))
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def run_differences(baseline: dict, candidate: dict) -> list[dict[str, Any]]:
    """What is recorded as different between the two tested systems; the measured change is about these."""
    known, servers = [], []
    for run in (baseline, candidate):
        metadata = json_object(run["metadata"])
        configuration = json_object(metadata.get("configuration"))
        known.append({"target_id": configuration.get("target_id"), **{name: run.get(name) for name in ("provider", "model_name", "model_version")},
                      **{f"settings.{name}": value for name, value in json_object(configuration.get("settings")).items()}})
        servers.append(json_object(metadata.get("fingerprint")))
    before, after = known
    # An older run has no settings, and an unset one is empty text: neither sent anything.
    pairs = {name: (before.get(name, ""), after.get(name, "")) for name in {**before, **after}}
    if before["target_id"] == after["target_id"]:
        # What a server says about itself counts only when both runs could read it.
        pairs |= {name: (servers[0][name], servers[1][name])
                  for name in ("server_version", "quantization", "digest", "response_model", "target_sha256") if name in servers[0] and name in servers[1]}
    return [{"name": name, "baseline": old, "candidate": new} for name, (old, new) in pairs.items() if old != new]


_PASSING_FIELD = re.compile(r"(?i:id|score|distance|date|time|_at|published)s?$|At$")


def _source_texts(node: Any) -> set[str]:
    if isinstance(node, dict):
        return {text for key, value in node.items() if not _PASSING_FIELD.search(key) for text in _source_texts(value)}
    if isinstance(node, list):
        return {text for value in node for text in _source_texts(value)}
    return {node.strip()} if isinstance(node, str) else set()


def sources_changed(baseline: list[tuple[str, Any]], candidate: list[tuple[str, Any]]) -> dict[str, int] | None:
    """In how many cases the replies name other sources or other source text; ids, scores and dates do not count."""
    seen: list[dict[str, set[str]]] = []
    for attempts in (baseline, candidate):
        cases: dict[str, set[str]] = {}
        for case, sources in attempts:
            if sources is not None:
                cases.setdefault(case, set()).update(_source_texts(sources))
        seen.append(cases)
    both = seen[0].keys() & seen[1].keys()
    return {"cases": sum(seen[0][case] != seen[1][case] for case in both), "of": len(both)} if both else None


def eligibility(runs: dict[str, dict], results: dict[str, list[TestResult]]) -> dict[str, Any]:
    issues: list[str] = []
    if any(run["status"] != "completed" for run in runs.values()):
        issues.append("only completed runs can be compared")
    metadata = [json_object(run["metadata"]) for run in runs.values()]
    configurations = [json_object(item.get("configuration")) for item in metadata]
    fields = {key: [run.get(key) for run in runs.values()] for key in (
        "provider", "dataset_version", "evaluation_mode", "mode", "temperature", "max_output_tokens", "repeat_count",
    )}
    fields["dataset_sha256"] = [item.get("dataset_sha256") for item in metadata]
    if all(run.get("mode") in REAL_MODES for run in runs.values()):
        # Between real executions the serving stack (Ollama vs an OpenAI-compatible
        # server) is part of the system under test, like model_name; mock vs real is not.
        del fields["provider"], fields["mode"]
    fields.update({key: [config.get(key) for config in configurations]
                   for key in ("oracle_profile", "timeout_seconds", "seed")})
    for key, values in fields.items():
        if any(value is None or value == "" for value in values):
            issues.append(f"unknown {key}")
        elif any(value != values[0] for value in values[1:]):
            issues.append(key)
    if len({config.get("top_p") for config in configurations}) > 1:  # unset on both sides is equal, so old runs stay comparable
        issues.append("top_p")

    evidence = []
    oracle_configs = []
    for run_id, rows in results.items():
        if not rows:
            issues.append(f"no stored evidence for {run_id}")
        cases: dict[str, set[int]] = defaultdict(set)
        configs = {}
        for row in rows:
            cases[row.test_case_id].add(row.attempt_index)
            config = json_object(row.oracle_details_json).get("input_config")
            if not isinstance(config, dict):
                issues.append("unknown input_config")
            configs[(row.test_case_id, row.attempt_index)] = config
        expected_attempts = set(range(1, runs[run_id]["repeat_count"] + 1))
        if any(indices != expected_attempts for indices in cases.values()):
            issues.append("incomplete attempt coverage/evidence")
        evidence.append({(row.test_case_id, row.attempt_index, row.prompt, row.expected_answer,
                         row.oracle_type, row.test_source, row.category) for row in rows})
        oracle_configs.append(configs)
    if any(item != evidence[0] for item in evidence[1:]):
        issues.append("test case coverage/evidence")
    if any(item != oracle_configs[0] for item in oracle_configs[1:]):
        issues.append("input_config")
    issues = list(dict.fromkeys(issues))
    return {"eligible": not issues, "research_only": bool(issues), "issues": issues}


REAL_MODES = {"real_local", "real_api"}


def _tally(rows: list[TestResult]) -> dict[str, tuple[int, int, str]]:
    counts: dict[str, list] = {}
    for row in rows:
        entry = counts.setdefault(row.test_case_id, [0, 0, row.category or "uncategorized"])
        entry[0] += int(row.is_correct)
        entry[1] += 1
    return {case: (passed, attempts, category) for case, (passed, attempts, category) in counts.items()}


def case_changes(baseline: list[TestResult], candidate: list[TestResult]) -> dict[str, list[dict[str, Any]]]:
    """Cases whose passed-attempt count moved between two eligible runs (same cases and attempts)."""
    before, after = _tally(baseline), _tally(candidate)
    changes = [{"test_case_id": case, "category": before[case][2], "attempts": before[case][1],
                "baseline_passed": before[case][0], "candidate_passed": after[case][0]}
               for case in sorted(before) if case in after and before[case][0] != after[case][0]]
    return {"regressions": [item for item in changes if item["candidate_passed"] < item["baseline_passed"]],
            "improvements": [item for item in changes if item["candidate_passed"] > item["baseline_passed"]]}


def sign_test_exact(improved_count: int, regressed_count: int, alpha: float = 0.05) -> dict[str, Any]:
    """Exact two-sided sign test (binomial p=0.5) on cases whose pass count went up vs down."""
    if improved_count < 0 or regressed_count < 0:
        raise ValueError("Discordant case counts must be non-negative.")
    n = improved_count + regressed_count
    if n == 0:
        p_value = 1.0
    else:
        k = min(improved_count, regressed_count)
        two_sided_tail = 2 * sum(math.comb(n, i) for i in range(k + 1))
        if two_sided_tail >= (1 << n):
            p_value = 1.0
        elif n <= 1000:
            p_value = two_sided_tail / (1 << n)
        else:
            p_value = math.exp(math.log(two_sided_tail) - n * math.log(2.0))
    is_significant = p_value < alpha
    # Ponytail: sign test ignores effect size, ~10% relative power loss vs sign-flip permutation on d_i; upgrade to that permutation.
    if is_significant and improved_count > regressed_count:
        verdict = "improved"
    elif is_significant and regressed_count > improved_count:
        verdict = "regressed"
    else:
        verdict = "within_noise"
    return {
        "method": "sign_test_exact",
        "p_value": round(p_value, 6),
        "discordant_pairs": n,
        "improved_cases": improved_count,
        "regressed_cases": regressed_count,
        "alpha": alpha,
        "is_significant": is_significant,
        "verdict": verdict,
    }


def _at_most(changed: int, cases: int, rate: float) -> float:
    """The chance that `changed` or fewer of `cases` change when each one changes with probability `rate`."""
    return sum(math.comb(cases, i) * rate**i * (1 - rate) ** (cases - i) for i in range(changed + 1))


def paired_difference(baseline: list[TestResult], candidate: list[TestResult], min_effect: float) -> dict[str, Any] | None:
    """Mean per-case pass-fraction difference (candidate - baseline), its 95% CI, and what this many cases can detect."""
    before, after = _tally(baseline), _tally(candidate)
    diffs = [(after[case][0] - before[case][0]) / before[case][1] for case in before if case in after]
    n = len(diffs)
    if n < 2:
        return None
    spread, center, changed = stdev(diffs), mean(diffs), sum(diff != 0 for diff in diffs)
    scale = (Z_95 + Z_POWER_80) * spread
    if changed < MIN_DISCORDANT:
        # Too few changes for a spread: the difference is at most the share of cases that can change (exact 95% bound).
        high = bisect_left(range(1000), True, key=lambda step: _at_most(changed, n, step / 1000) <= 0.05) / 1000
        low = -high
        needed = bisect_left(range(10**9), True, key=lambda cases: _at_most(changed, cases, min_effect) <= 0.05)
    else:
        margin = t_critical_95(n - 1) * spread / math.sqrt(n)
        low, high = max(-1.0, center - margin), min(1.0, center + margin)
        needed = math.ceil((scale / min_effect) ** 2)
    return {
        "mean": center,
        "ci_low": low,
        "ci_high": high,
        "cases": n,
        "mde": min(1.0, max(scale / math.sqrt(n), MIN_DISCORDANT / n)),
        "min_effect": min_effect,
        "cases_needed": needed,
        "bound_only": changed < MIN_DISCORDANT,
    }


def rules_out_min_effect(paired: dict[str, Any] | None) -> bool:
    """The whole interval is closer to zero than the smallest difference worth detecting."""
    return paired is not None and max(-paired["ci_low"], paired["ci_high"]) <= paired["min_effect"]


def _compare(baseline: list[TestResult], candidate: list[TestResult], min_effect: float) -> dict[str, Any]:
    changes = case_changes(baseline, candidate)
    significance = sign_test_exact(len(changes["improvements"]), len(changes["regressions"]))
    paired = paired_difference(baseline, candidate, min_effect)
    if significance["verdict"] == "within_noise" and not rules_out_min_effect(paired):
        significance["verdict"] = "inconclusive"
    return {"case_changes": changes, "statistical_significance": significance, "paired_difference": paired}


def compare_runs(baseline: list[TestResult], candidate: list[TestResult], min_effect: float = 0.10) -> dict[str, Any]:
    """Case changes, sign test and paired difference.

    `within_noise` means the data rule out min_effect. A verdict that changes when the cases with
    failed calls are left out is `inconclusive`: it says something about the calls, not the answers.
    """
    outcome = _compare(baseline, candidate, min_effect)
    affected = {row.test_case_id for row in [*baseline, *candidate] if row.call_failed}
    if not affected:
        return {**outcome, "failed_calls": None}
    answered = _compare([row for row in baseline if row.test_case_id not in affected],
                        [row for row in candidate if row.test_case_id not in affected], min_effect)
    counted, left_out = (item["statistical_significance"]["verdict"] for item in (outcome, answered))
    if counted != left_out:
        outcome["statistical_significance"]["verdict"] = "inconclusive"
    return {**outcome, "failed_calls": {
        "cases": len(affected), "baseline": sum(row.call_failed for row in baseline), "candidate": sum(row.call_failed for row in candidate),
        "verdict_counted": counted, "verdict_left_out": left_out}}
