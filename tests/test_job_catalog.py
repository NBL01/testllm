from __future__ import annotations

import tomllib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from llm_reliability_analytics.ingestion import loader
from llm_reliability_analytics.ingestion.loader import load_test_cases, resolve_input_path
from llm_reliability_analytics.main import app
from llm_reliability_analytics.runner.client_factory import build_llm_client
from llm_reliability_analytics.runner.mock_client import MockLLMClient
from llm_reliability_analytics.runner.ollama_client import OllamaLLMClient
from llm_reliability_analytics.runner.test_runner import TestRunner as Runner
from llm_reliability_analytics.workflow import evaluation_job_options as catalog


def test_options_expose_three_mock_models() -> None:
    payload = TestClient(app).get("/evaluation-jobs/options").json()

    assert payload["models_by_provider"]["mock"] == [
        "mock-baseline", "mock-noisy", "mock-failing",
    ]


SOURCE_MODE = {"synthetic": "exploratory"}


def test_catalog_has_truthful_presets() -> None:
    payload = catalog.get_evaluation_job_options().model_dump()
    datasets = {entry["id"]: entry for entry in payload["datasets"]}

    assert set(datasets) == {"curated_realistic_v2", "sample_test_cases.jsonl", "regression_v1", "adversarial_v1", "llm_eval_v2_300", "all_oracles_smoke"}
    for entry in datasets.values():
        assert set(entry) == {"id", "label", "input_path", "dataset_version", "evaluation_mode"}
        assert entry["label"].strip()
        cases, summary = load_test_cases(entry["input_path"])
        assert cases
        assert summary.invalid_rows == 0
        assert summary.dataset_versions == [entry["dataset_version"]]
        # Synthetic cases have no matching mode of their own; they are exploratory, never "regression".
        assert {SOURCE_MODE.get(source, source) for source in summary.test_source_distribution} == {entry["evaluation_mode"]}

    sample = datasets["sample_test_cases.jsonl"]
    regression = datasets["regression_v1"]
    assert resolve_input_path(sample["input_path"]) == resolve_input_path(regression["input_path"])
    assert regression["dataset_version"] == "v1"
    assert "sample" in regression["label"].lower()
    assert "alias" in regression["label"].lower()
    assert datasets["adversarial_v1"]["input_path"] == "data/adversarial/mvp_adversarial_v1.jsonl"
    assert datasets["adversarial_v1"]["dataset_version"] == "adversarial_v1"


def test_adversarial_fixture_is_valid_and_keeps_per_case_oracles() -> None:
    path = resolve_input_path("data/adversarial/mvp_adversarial_v1.jsonl")
    assert path.is_file()
    cases, summary = load_test_cases(path)

    assert len(cases) >= 5
    assert len({case.id for case in cases}) == len(cases)
    assert summary.invalid_rows == 0
    assert summary.dataset_versions == ["adversarial_v1"]
    assert summary.test_source_distribution == {"adversarial": len(cases)}
    assert {case.oracle_type.value for case in cases} >= {"keyword_match", "regex_match", "json_schema"}
    assert all(case.metadata.get("keywords") for case in cases if case.oracle_type.value == "keyword_match")


def test_named_noisy_mock_changes_outputs_reproducibly() -> None:
    prompts = ["What is the capital of Japan?"] * 40
    baseline = build_llm_client("mock", "mock", "mock-baseline", seed=42)
    noisy = build_llm_client("mock", "mock", "mock-noisy", seed=42)
    replay = build_llm_client("mock", "mock", "mock-noisy", seed=42)
    other_seed = build_llm_client("mock", "mock", "mock-noisy", seed=43)

    baseline_outputs = [baseline.generate(prompt) for prompt in prompts]
    noisy_outputs = [noisy.generate(prompt) for prompt in prompts]

    assert noisy_outputs != baseline_outputs
    assert noisy_outputs == [replay.generate(prompt) for prompt in prompts]
    assert noisy_outputs != [other_seed.generate(prompt) for prompt in prompts]
    assert noisy.mode == "semi_random"
    assert noisy.failure_rate == 0.0


def test_named_failing_mock_always_raises_reproducibly() -> None:
    for seed in (42, 43):
        client = build_llm_client("mock", "mock", "mock-failing", seed=seed)
        for prompt in ("What is 2 + 2?", "unrecognized prompt", ""):
            with pytest.raises(RuntimeError, match="mock_generation_error"):
                client.generate(prompt)
        assert client.mode == "semi_random"
        assert client.failure_rate == 1.0


@pytest.mark.parametrize("model_name", [None, "unlisted-mock-label", "mock-baseline"])
@pytest.mark.parametrize("mode,failure_rate", [("deterministic", 0.0), ("semi_random", 0.0), ("semi_random", 1.0)])
def test_direct_mock_configuration_matches_mock_client(model_name, mode, failure_rate) -> None:
    client = build_llm_client(
        "mock", "mock", model_name, mock_mode=mode, seed=17, failure_rate=failure_rate,
    )
    expected = MockLLMClient(mode=mode, seed=17, failure_rate=failure_rate)

    assert client.mode == expected.mode
    assert client.seed == expected.seed
    assert client.failure_rate == expected.failure_rate
    for _ in range(20):
        if failure_rate == 1.0:
            with pytest.raises(RuntimeError, match="mock_generation_error"):
                client.generate("What is the capital of Japan?")
        else:
            assert client.generate("What is the capital of Japan?") == expected.generate("What is the capital of Japan?")


@pytest.mark.parametrize("provider,run_mode", [("ollama", "mock"), ("local", "mock"), ("mock", "real_local")])
def test_mock_presets_do_not_override_real_local_routing(provider, run_mode) -> None:
    assert isinstance(build_llm_client(provider, run_mode, "mock-failing"), OllamaLLMClient)


@pytest.mark.parametrize("dataset_id", ["sample_test_cases.jsonl", "regression_v1", "adversarial_v1"])
@pytest.mark.parametrize("model_name", ["mock-baseline", "mock-noisy", "mock-failing"])
def test_every_catalog_preset_runs_with_each_mock_model(dataset_id, model_name) -> None:
    payload = catalog.get_evaluation_job_options().model_dump()
    dataset = next(entry for entry in payload["datasets"] if entry["id"] == dataset_id)
    cases, _ = load_test_cases(dataset["input_path"])
    runner = Runner(build_llm_client("mock", "mock", model_name, seed=42))

    results = runner.run(cases)

    assert len(results) == len(cases)
    assert {result.dataset_version for result in results} == {dataset["dataset_version"]}
    if model_name == "mock-failing":
        assert all(result.error_type == "RuntimeError" and result.raw_output is None for result in results)
    else:
        assert all(result.error_type is None and result.raw_output is not None for result in results)


def test_the_wheel_ships_every_built_in_dataset(tmp_path, monkeypatch):
    root = Path(__file__).resolve().parents[1]
    shipped = tomllib.loads((root / "pyproject.toml").read_text())["tool"]["hatch"]["build"]["targets"]["wheel"]["force-include"]
    for dataset in catalog.get_evaluation_job_options().datasets:
        assert shipped[dataset.input_path] == f"llm_reliability_analytics/{dataset.input_path}"

    # An installed wheel has no repository around it, only the package directory.
    bundled = tmp_path / "data" / "raw" / "only_in_wheel.jsonl"
    bundled.parent.mkdir(parents=True)
    bundled.write_text("")
    monkeypatch.setattr(loader, "PACKAGE_DIR", tmp_path)
    assert resolve_input_path("data/raw/only_in_wheel.jsonl") == bundled
