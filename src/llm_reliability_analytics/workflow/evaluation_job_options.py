"""Option discovery for evaluation-job creation UIs."""

from __future__ import annotations

from pydantic import BaseModel, Field

from llm_reliability_analytics.ingestion.config_loader import config_file, loaded_config
from llm_reliability_analytics.i18n import DEFAULT_LOCALE, SUPPORTED_LOCALES, localize, normalize_locale
from llm_reliability_analytics.models.config import Settings, accepted_settings
from llm_reliability_analytics.models.domain import EvaluationMode, OracleType
from llm_reliability_analytics.runner.llm_client import OPTIONAL_OLLAMA_MODELS, RECOMMENDED_OLLAMA_MODELS
from llm_reliability_analytics.runner.openai_compatible_client import configured_base_url
from llm_reliability_analytics.storage.test_set_repository import list_test_sets

_DATASET_LABELS: dict[str, dict[str, str]] = {
    "curated_realistic_v2": {
        "en": "Curated realistic benchmark (30 cases, 7 categories, 5 oracles)",
        "ru": "Курируемый реалистичный бенчмарк (30 кейсов, 7 категорий, 5 оракулов)",
    },
    "sample_test_cases.jsonl": {
        "en": "Sample test cases (v1)",
        "ru": "Базовый набор тест-кейсов (v1)",
    },
    "regression_v1": {
        "en": "Regression v1 (sample alias; dataset v1)",
        "ru": "Регрессия v1 (алиас базового набора; датасет v1)",
    },
    "adversarial_v1": {
        "en": "MVP adversarial v1",
        "ru": "Состязательный набор MVP v1",
    },
    "llm_eval_v2_300": {
        "en": "LLM eval v2 (300 synthetic cases, 7 categories, 5 oracle types)",
        "ru": "LLM eval v2 (300 синтетических кейсов, 7 категорий, 5 типов оракулов)",
    },
    "all_oracles_smoke": {
        "en": "All-oracles smoke (7 cases, one per oracle)",
        "ru": "Смоук-тест всех оракулов (7 кейсов, по одному на оракул)",
    },
}


class DatasetOption(BaseModel):
    id: str
    label: str
    input_path: str
    dataset_version: str
    evaluation_mode: str


class TargetOption(BaseModel):
    id: str
    provider: str
    model: str
    model_version: str
    settings: Settings = Field(description="What a job on this target may change, with the defaults.")
    not_sent: list[str] = Field(description="Generation settings of a job that this target never receives.")


class EvaluationJobOptionsResponse(BaseModel):
    providers: list[str]
    models_by_provider: dict[str, list[str]]
    settings_by_provider: dict[str, Settings]
    datasets: list[DatasetOption]
    oracle_profiles: list[str]
    oracle_types: list[str]
    evaluation_modes: list[str]
    openai_compatible_base_url: str
    targets: list[TargetOption] = Field(default_factory=list)
    target_required: bool = Field(default=False, description="True with a config file: a job then cannot use a built-in model.")
    defaults: dict[str, float | int | None] | None = None
    locale: str = DEFAULT_LOCALE
    supported_locales: list[str] = Field(default_factory=lambda: list(SUPPORTED_LOCALES))


def get_evaluation_job_options(locale: str = DEFAULT_LOCALE) -> EvaluationJobOptionsResponse:
    active_locale = normalize_locale(locale)
    providers = ["mock", "ollama", "local", "openai_compatible"]
    ollama_models = _dedupe_ordered([*RECOMMENDED_OLLAMA_MODELS, *OPTIONAL_OLLAMA_MODELS])
    models_by_provider = {
        "mock": ["mock-baseline", "mock-noisy", "mock-failing"],
        "ollama": ollama_models,
        "local": ollama_models,
        "openai_compatible": [],  # Free-text model names; the configured endpoint decides what exists.
    }
    evaluation_modes = [mode.value for mode in EvaluationMode]
    config = loaded_config()
    return EvaluationJobOptionsResponse(
        providers=providers,
        models_by_provider=models_by_provider,
        settings_by_provider={provider: accepted_settings(provider) for provider in providers},
        datasets=[
            *(DatasetOption(id=f"set:{item.name}", label=f"{item.name} · v{item.version}", input_path=item.input_path,
                            dataset_version=f"{item.name} v{item.version}", evaluation_mode="regression") for item in list_test_sets()),
            DatasetOption(
                id="curated_realistic_v2",
                label=localize(_DATASET_LABELS["curated_realistic_v2"], active_locale),
                input_path="data/raw/curated_realistic_v2.jsonl",
                dataset_version="curated-realistic-v2",
                evaluation_mode="regression",
            ),
            DatasetOption(
                id="sample_test_cases.jsonl",
                label=localize(_DATASET_LABELS["sample_test_cases.jsonl"], active_locale),
                input_path="data/raw/sample_test_cases.jsonl",
                dataset_version="v1",
                evaluation_mode="regression",
            ),
            DatasetOption(
                id="regression_v1",
                label=localize(_DATASET_LABELS["regression_v1"], active_locale),
                input_path="data/raw/sample_test_cases.jsonl",
                dataset_version="v1",
                evaluation_mode="regression",
            ),
            DatasetOption(
                id="adversarial_v1",
                label=localize(_DATASET_LABELS["adversarial_v1"], active_locale),
                input_path="data/adversarial/mvp_adversarial_v1.jsonl",
                dataset_version="adversarial_v1",
                evaluation_mode="adversarial",
            ),
            DatasetOption(
                id="llm_eval_v2_300",
                label=localize(_DATASET_LABELS["llm_eval_v2_300"], active_locale),
                input_path="data/raw/llm_eval_dataset_v2_300.jsonl",
                dataset_version="v2.0-demo",
                evaluation_mode="exploratory",  # synthetic cases are not a regression baseline
            ),
            DatasetOption(
                id="all_oracles_smoke",
                label=localize(_DATASET_LABELS["all_oracles_smoke"], active_locale),
                input_path="data/raw/all_oracles_smoke.jsonl",
                dataset_version="v_oracles",
                evaluation_mode="regression",
            ),
            *(DatasetOption(id=f"config:{item.id}", label=item.id, input_path=item.path, dataset_version=item.version or "",
                            evaluation_mode="regression") for item in (config.datasets if config else [])),
        ],
        oracle_types=[kind.value for kind in OracleType],
        oracle_profiles=["default"],  # Oracle choice lives on each dataset row, not a profile.
        evaluation_modes=evaluation_modes,
        openai_compatible_base_url=configured_base_url(),
        targets=[TargetOption(id=t.id, provider=t.provider, model=t.model, model_version=t.model_version, settings=t.accepted_settings(),
                              not_sent=t.not_sent()) for t in config.targets] if config else [],
        target_required=bool(config_file()),
        defaults=config.defaults.job_fields() if config and config_file() else None,
        locale=active_locale,
        supported_locales=list(SUPPORTED_LOCALES),
    )


def _dedupe_ordered(items: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        normalized = item.strip()
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        result.append(normalized)
    return result
