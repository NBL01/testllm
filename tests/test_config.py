"""llmrel.yaml loader errors, relative paths, and the committed JSON Schema and example."""

import json
from pathlib import Path

import pytest

from llm_reliability_analytics.cli.llmrel import main
from llm_reliability_analytics.ingestion.config_loader import ConfigError, load_config

DOCS = Path(__file__).resolve().parents[1] / "docs"
VALID = """\
version: 1
targets:
  - id: local
    provider: mock
    model: mock-baseline
datasets:
  - id: sample
    path: data.jsonl
"""


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "llmrel.yaml"
    path.write_text(text)
    return path


def error_of(tmp_path: Path, text: str) -> str:
    with pytest.raises(ConfigError) as caught:
        load_config(write(tmp_path, text))
    return str(caught.value)


def test_valid_config_applies_defaults_and_resolves_relative_dataset_paths(tmp_path):
    config = load_config(write(tmp_path, VALID))
    assert config.defaults.repeat_count == 1 and (config.defaults.max_tokens, config.defaults.timeout) == (512, 120.0)
    assert config.datasets[0].path == str(tmp_path.resolve() / "data.jsonl")
    absolute = load_config(write(tmp_path, VALID.replace("data.jsonl", "/abs/data.jsonl")))
    assert absolute.datasets[0].path == "/abs/data.jsonl"


def test_unknown_key_names_key_and_line(tmp_path):
    message = error_of(tmp_path, VALID.replace("    model: mock-baseline\n", "    model: mock-baseline\n    top_p: 0.9\n"))
    assert message.endswith("llmrel.yaml:6: targets.0.top_p: Extra inputs are not permitted")


def test_invalid_value_names_dotted_key_and_line(tmp_path):
    message = error_of(tmp_path, VALID.replace("provider: mock", "provider: nope"))
    assert "llmrel.yaml:4: targets.0.provider: Input should be 'mock'" in message


def test_unknown_version_and_missing_section(tmp_path):
    assert "llmrel.yaml:1: version: Input should be 1" in error_of(tmp_path, VALID.replace("version: 1", "version: 2"))
    assert "datasets: Field required" in error_of(tmp_path, VALID.split("datasets:")[0])


def test_duplicate_yaml_key_names_the_line(tmp_path):
    message = error_of(tmp_path, VALID.replace("    model: mock-baseline\n", "    model: a\n    model: b\n"))
    assert message.endswith("llmrel.yaml:6: duplicate key 'model'")


def test_duplicate_target_id_names_the_id(tmp_path):
    twice = VALID.replace("datasets:", "  - id: local\n    provider: mock\n    model: x\ndatasets:")
    message = error_of(tmp_path, twice)
    assert "llmrel.yaml:2: targets: Value error, duplicate target id 'local'" in message


def test_yaml_syntax_error_names_the_line(tmp_path):
    message = error_of(tmp_path, "version: 1\ntargets: [unclosed\ndatasets: x\n")
    assert message.startswith(f"{tmp_path / 'llmrel.yaml'}:3: invalid YAML")


def test_top_level_must_be_a_mapping(tmp_path):
    assert "top level must be a mapping" in error_of(tmp_path, "- a\n- b\n")
    assert "top level must be a mapping" in error_of(tmp_path, "")


def test_committed_schema_matches_the_models(capsys):
    assert main(["schema"]) == 0
    assert (DOCS / "llmrel.schema.json").read_text() == capsys.readouterr().out, (
        "docs/llmrel.schema.json is stale; regenerate: llmrel schema > docs/llmrel.schema.json")
    assert json.loads((DOCS / "llmrel.schema.json").read_text())["additionalProperties"] is False


def test_example_config_loads():
    config = load_config(DOCS / "llmrel.example.yaml")
    assert Path(config.datasets[0].path).name == "curated_realistic_v2.jsonl"
    assert Path(config.datasets[0].path).exists()
