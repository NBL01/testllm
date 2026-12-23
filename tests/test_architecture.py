"""Dependencies point inward (docs/PRODUCT_DIRECTION_SPEC.md section 2); known violations are listed explicitly."""

import ast
from pathlib import Path

ROOT = "llm_reliability_analytics"
SRC = Path(__file__).resolve().parents[1] / "src" / ROOT

DOMAIN = {"models", "oracles", "analytics"}
THIRD_PARTY_BANNED_IN_DOMAIN = {"fastapi", "duckdb", "pandas", "httpx"}
# layer package -> packages (and third-party modules) it must not import
FORBIDDEN = {
    **{package: {"storage", "api", "runner", "workflow", "cli", "reporting", "ingestion"} | THIRD_PARTY_BANNED_IN_DOMAIN
       for package in DOMAIN},
    "workflow": {"api", "cli", "fastapi"},
    "api": {"storage", "runner"},
    "cli": {"storage", "runner"},
    **{package: {"api", "workflow", "cli"} for package in ("storage", "runner", "reporting", "ingestion")},
}

# Ponytail: known violations kept as explicit pairs; delete a line when its import is removed.
ALLOWED = {
    ("api.internal", "storage.db"),
    ("api.routes", "runner.llm_client"),
    ("api.routes", "runner.ollama_client"),
    ("api.routes", "storage.duckdb_store"),
    ("api.routes", "storage.evaluation_job_repository"),
    ("reporting.markdown", "workflow.service"),
}


def _imports(source: str) -> set[str]:
    """Imported module names, with the package prefix removed from internal ones."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.add(node.module)
            if node.module == ROOT:
                names.update(f"{ROOT}.{alias.name}" for alias in node.names)
    return {name.removeprefix(f"{ROOT}.") for name in names}


def violations(module: str, source: str) -> set[tuple[str, str]]:
    forbidden = FORBIDDEN.get(module.split(".")[0], set())
    return {(module, name) for name in _imports(source) if name.split(".")[0] in forbidden}


def _all_violations() -> set[tuple[str, str]]:
    found: set[tuple[str, str]] = set()
    for path in SRC.rglob("*.py"):
        module = ".".join(path.relative_to(SRC).with_suffix("").parts).removesuffix(".__init__")
        found |= violations(module, path.read_text(encoding="utf-8"))
    return found


def test_no_new_layer_violations() -> None:
    assert _all_violations() - ALLOWED == set()


def test_allowlist_has_no_stale_entries() -> None:
    assert ALLOWED - _all_violations() == set()


def test_checker_catches_a_domain_module_importing_storage() -> None:
    source = f"import pandas\nfrom {ROOT}.storage.db import get_connection\nfrom {ROOT}.models import domain\n"
    assert violations("analytics.fake", source) == {("analytics.fake", "pandas"), ("analytics.fake", "storage.db")}
    assert violations("storage.fake", source) == set()


def test_the_tests_run_on_the_package_versions_users_install() -> None:
    pins = {name: {line.split(" ")[0] for line in (SRC.parents[1] / name).read_text().splitlines() if "==" in line and line[0].isalnum()}
            for name in ("requirements.lock", "requirements-dev.lock")}
    assert pins["requirements.lock"] and pins["requirements.lock"] <= pins["requirements-dev.lock"]
