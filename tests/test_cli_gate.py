"""llmrel run as a subprocess against the mock provider: one test per exit code, JUnit and baseline round trip."""

import json
import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = str(ROOT / "src")
RAW = ROOT / "data" / "raw"
SAMPLE = {"input_path": "sample_test_cases.jsonl", "limit": 12, "repeat_count": 2}
CURATED = {"input_path": "curated_realistic_v2.jsonl", "limit": 30, "repeat_count": 2}


def run_config(tmp_path: Path, name: str, config: dict, *flags: str, env: dict | None = None):
    config_file = tmp_path / f"{name}-llmrel.yaml"
    config_file.write_text(json.dumps(config))  # JSON is valid YAML
    out = tmp_path / f"{name}.json"
    command = [sys.executable, "-m", "llm_reliability_analytics.cli.llmrel", "run", "--config", str(config_file),
               "--out", str(out), "--db", str(tmp_path / f"{name}.duckdb"), *flags]
    process = subprocess.run(command, capture_output=True, text=True, timeout=300,
                             env={**os.environ, "PYTHONPATH": SRC, **(env or {})})
    return process, out


def llmrel(tmp_path: Path, name: str, job: dict, *flags: str, env: dict | None = None):
    dataset = {"id": "d", "path": str(RAW / job.get("input_path", "sample_test_cases.jsonl"))}
    dataset.update({key: job[key] for key in ("limit", "quarantine") if key in job})
    config = {"version": 1,
              "targets": [{"id": "t", "provider": job.get("provider", "mock"),
                           "model": job.get("model_name", "mock-baseline")}],
              "defaults": {"repeat_count": job.get("repeat_count", 1)}, "datasets": [dataset]}
    return run_config(tmp_path, name, config, *flags, env=env)


def junit(path: Path) -> ET.Element:
    return ET.parse(path).getroot()


@pytest.fixture(scope="module")
def baseline(tmp_path_factory) -> Path:
    tmp_path = tmp_path_factory.mktemp("baseline")
    process, out = llmrel(tmp_path, "baseline", {**SAMPLE, "model_name": "mock-baseline"})
    assert process.returncode == 0, process.stderr
    return out


def test_exit_0_pass_and_failing_cases_are_not_gate_failures(tmp_path):
    process, out = llmrel(tmp_path, "pass", {**SAMPLE, "model_name": "mock-baseline"},
                          "--min-pass-rate", "0.5", "--junit", str(tmp_path / "j.xml"))
    assert process.returncode == 0, process.stderr
    assert json.loads(out.read_text())["report"]["failed"] > 0
    suite = junit(tmp_path / "j.xml")
    assert [case.get("name") for case in suite.iter("testcase")] == ["min-pass-rate"]
    assert suite.find(".//failure") is None


def test_exit_0_inconclusive_is_skipped_and_fails_only_on_request(tmp_path, baseline):
    curated_baseline, _ = llmrel(tmp_path, "curated-base", {**CURATED, "model_name": "mock-baseline"})
    assert curated_baseline.returncode == 0, curated_baseline.stderr
    flags = ("--baseline", str(tmp_path / "curated-base.json"))
    process, out = llmrel(tmp_path, "noisy", {**CURATED, "model_name": "mock-noisy"},
                          *flags, "--junit", str(tmp_path / "j.xml"))
    assert process.returncode == 0, process.stderr
    assert json.loads(out.read_text())["comparison"]["statistical_significance"]["verdict"] == "inconclusive"
    suite = junit(tmp_path / "j.xml")
    message = suite.find(".//skipped").get("message")
    assert message.startswith("inconclusive:") and "30 cases can show a drop of about" in message and "10% needs about" in message
    assert suite.find(".//failure") is None

    strict, _ = llmrel(tmp_path, "strict", {**CURATED, "model_name": "mock-noisy"},
                       *flags, "--junit", str(tmp_path / "j2.xml"), "--fail-on-inconclusive")
    assert strict.returncode == 1
    assert junit(tmp_path / "j2.xml").find(".//failure") is not None


def test_exit_1_regression_against_baseline(tmp_path, baseline):
    process, out = llmrel(tmp_path, "failing", {**SAMPLE, "model_name": "mock-failing"},
                          "--baseline", str(baseline), "--junit", str(tmp_path / "j.xml"))
    assert process.returncode == 1, process.stderr
    decision = json.loads(out.read_text())["decision"]
    assert decision["exit_code"] == 1 and "regressed" in decision["reason"]
    assert "12 cases had failed calls (baseline 0, candidate 24): regressed with these cases, inconclusive without them" in decision["reason"]
    failure = junit(tmp_path / "j.xml").find(".//failure")
    assert failure.get("message") == failure.text and "sign test" in failure.get("message")


def test_exit_1_min_pass_rate_violated(tmp_path):
    process, _ = llmrel(tmp_path, "low", {**SAMPLE, "model_name": "mock-failing"}, "--min-pass-rate", "0.9")
    assert process.returncode == 1


def test_exit_3_unreachable_endpoint(tmp_path):
    job = {**SAMPLE, "limit": 2, "provider": "openai_compatible", "model_name": "any-model"}
    process, _ = llmrel(tmp_path, "down", job, "--junit", str(tmp_path / "j.xml"),
                        env={"LLM_RELIABILITY_OPENAI_BASE_URL": "http://127.0.0.1:9/v1"})
    assert process.returncode == 3
    assert junit(tmp_path / "j.xml").find(".//error") is not None


def test_exit_4_bad_flag_missing_baseline_and_bad_config(tmp_path):
    job = {**SAMPLE, "limit": 2, "model_name": "mock-baseline"}
    assert llmrel(tmp_path, "flag", job, "--no-such-flag")[0].returncode == 4
    assert subprocess.run([sys.executable, "-m", "llm_reliability_analytics.cli.llmrel"],
                          capture_output=True, env={**os.environ, "PYTHONPATH": SRC}).returncode == 4
    missing, _ = llmrel(tmp_path, "nobase", job, "--baseline", str(tmp_path / "absent.json"))
    assert missing.returncode == 4 and "baseline" in missing.stderr
    bad = llmrel(tmp_path, "badconfig", {"provider": "nope"})[0]
    assert bad.returncode == 4 and "badconfig-llmrel.yaml:1: targets.0.provider" in bad.stderr


def test_exit_4_gates_on_multiple_targets_need_a_choice_and_pick_by_id(tmp_path):
    dataset = {"id": "d", "path": str(RAW / "sample_test_cases.jsonl"), "limit": 2}
    config = {"version": 1, "targets": [{"id": "a", "provider": "mock", "model": "mock-baseline"},
                                        {"id": "b", "provider": "mock", "model": "mock-failing"}],
              "datasets": [dataset]}
    process, _ = run_config(tmp_path, "multi", config, "--min-pass-rate", "0.5")
    assert process.returncode == 4 and "--min-pass-rate needs --target; available: a, b" in process.stderr
    wrong, _ = run_config(tmp_path, "wrong", config, "--target", "c")
    assert wrong.returncode == 4 and "unknown target 'c'" in wrong.stderr
    chosen, out = run_config(tmp_path, "chosen", config, "--target", "b")
    assert chosen.returncode == 0, chosen.stderr
    assert json.loads(out.read_text())["job"]["model_name"] == "mock-failing"


def test_exit_4_baseline_not_eligible(tmp_path, baseline):
    job = {**SAMPLE, "limit": 8, "model_name": "mock-baseline"}
    process, out = llmrel(tmp_path, "other", job, "--baseline", str(baseline))
    assert process.returncode == 4 and "baseline not eligible" in process.stderr
    assert json.loads(out.read_text())["comparison"]["eligibility"]["eligible"] is False


def test_exit_5_empty_dataset(tmp_path):
    empty = tmp_path / "empty.jsonl"
    empty.write_text("")
    process, _ = llmrel(tmp_path, "empty", {"input_path": str(empty), "model_name": "mock-baseline"})
    assert process.returncode == 5, process.stderr


def test_run_json_round_trips_as_baseline(tmp_path, baseline):
    process, out = llmrel(tmp_path, "again", {**SAMPLE, "model_name": "mock-baseline"}, "--baseline", str(baseline))
    assert process.returncode == 0, process.stderr
    document = json.loads(out.read_text())
    assert document["schema_version"] == 1
    assert document["comparison"]["eligibility"]["eligible"] is True
    assert document["comparison"]["case_changes"] == {"regressions": [], "improvements": []}
    assert "dataset_snapshot" not in document["job"]


def test_quarantined_cases_run_but_do_not_gate(tmp_path, baseline):
    rows = json.loads(baseline.read_text())["results"]
    passing = sorted({row["test_case_id"] for row in rows if row["is_correct"]})
    failing = sorted({row["test_case_id"] for row in rows if not row["is_correct"]})
    floor, out = llmrel(tmp_path, "floor", {**SAMPLE, "quarantine": [*failing, "no-such-case"]}, "--min-pass-rate", "1.0")
    assert floor.returncode == 0, floor.stderr
    assert "not in this run: no-such-case" in floor.stderr
    document = json.loads(out.read_text())
    assert document["quarantined"] == failing and document["report"]["failed"] > 0

    # The same run fails the baseline gate in test_exit_1_regression_against_baseline.
    regressed, _ = llmrel(tmp_path, "regressed", {**SAMPLE, "model_name": "mock-failing", "quarantine": passing},
                          "--baseline", str(baseline))
    assert regressed.returncode == 0, regressed.stderr
    everything, _ = llmrel(tmp_path, "everything", {**SAMPLE, "quarantine": passing + failing})
    assert everything.returncode == 5


def test_two_targets_without_a_choice_print_the_recommendation(tmp_path):
    config = {"version": 1, "targets": [{"id": "good", "provider": "mock", "model": "mock-baseline"},
                                        {"id": "broken", "provider": "mock", "model": "mock-failing"}],
              "datasets": [{"id": "d", "path": str(RAW / "curated_realistic_v2.jsonl")}]}
    process, out = run_config(tmp_path, "study", config)
    assert process.returncode == 0, process.stderr
    assert "llmrel: insufficient_evidence" in process.stdout and "1. good: pass rate" in process.stdout
    study = json.loads(out.read_text())["study"]
    assert study["repeat_count"] == 3 and study["recommendation"]["ranking"][1]["standing"] == "failed_calls"
