"""Load `llmrel.yaml` into a RunConfig; every error names the file, line and dotted key."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from llm_reliability_analytics.models.config import RunConfig
from llm_reliability_analytics.storage.connection_repository import saved_targets


CONFIG_ENV = "LLM_RELIABILITY_CONFIG"


class ConfigError(ValueError):
    """Raised when the config file cannot be read or does not match the schema."""


def _duplicate_keys(node: yaml.Node, seen: set[int] | None = None) -> list[tuple[int, str]]:
    seen = set() if seen is None else seen
    if id(node) in seen:
        return []
    seen.add(id(node))
    found: list[tuple[int, str]] = []
    if isinstance(node, yaml.MappingNode):
        keys: set[Any] = set()
        for key, value in node.value:
            if isinstance(key, yaml.ScalarNode):
                if key.value in keys:
                    found.append((key.start_mark.line + 1, key.value))
                keys.add(key.value)
            found += _duplicate_keys(value, seen)
    elif isinstance(node, yaml.SequenceNode):
        for item in node.value:
            found += _duplicate_keys(item, seen)
    return found


def _line_of(root: yaml.Node, loc: tuple[int | str, ...]) -> int:
    node, line = root, root.start_mark.line + 1
    for step in loc:
        if isinstance(node, yaml.MappingNode) and isinstance(step, str):
            match = next(((k, v) for k, v in node.value if k.value == step), None)
            if match is None:
                break
            node, line = match[1], match[0].start_mark.line + 1
        elif isinstance(node, yaml.SequenceNode) and isinstance(step, int) and step < len(node.value):
            node = node.value[step]
            line = node.start_mark.line + 1
        else:
            break
    return line


def load_config(path: str | Path) -> RunConfig:
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ConfigError(f"cannot read config {path}: {exc}") from exc
    return parse_config(text, str(path), path.resolve().parent)


def parse_config(text: str, path: str, base: Path) -> RunConfig:
    """`path` is only named in errors; relative paths in the text start at `base`."""
    try:
        root = yaml.compose(text)
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        problem = getattr(exc, "problem", None) or str(exc)
        raise ConfigError(f"{path}:{mark.line + 1 if mark else 1}: invalid YAML: {problem}") from None  # the chained PyYAML error prints the source line
    if not isinstance(data, dict) or root is None:
        raise ConfigError(f"{path}:1: the top level must be a mapping with version, targets and datasets")
    duplicates = _duplicate_keys(root)
    if duplicates:
        raise ConfigError("\n".join(f"{path}:{line}: duplicate key '{key}'" for line, key in duplicates))
    try:
        config = RunConfig.model_validate(data)
    except ValidationError as exc:
        raise ConfigError("\n".join(
            f"{path}:{_line_of(root, error['loc'])}: {'.'.join(map(str, error['loc'])) or '(root)'}: {error['msg']}"
            for error in exc.errors())) from exc
    return config.model_copy(update={
        "datasets": [dataset.model_copy(update={"path": str(base / dataset.path)}) for dataset in config.datasets],
        "targets": [target.model_copy(update={"python": target.python.model_copy(update={"path": str((base / target.python.path).resolve())})})
                    if target.python else target for target in config.targets]})


def config_file() -> str:
    """The path in LLM_RELIABILITY_CONFIG; empty when the server runs without a file."""
    return os.getenv(CONFIG_ENV, "").strip()


def loaded_config() -> RunConfig | None:
    """The config file and the connections saved in the app, read fresh each call; an entry of the file wins. None without either."""
    config = load_config(config_file()) if config_file() else None
    targets = list(config.targets) if config else []
    listed = {target.id for target in targets}
    targets += [target for target in saved_targets() if target.id not in listed]
    if config is None:
        return RunConfig(version=1, targets=targets) if targets else None
    return config.model_copy(update={"targets": targets})
