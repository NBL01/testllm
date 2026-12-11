from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from llm_reliability_analytics.i18n import DEFAULT_LOCALE, SUPPORTED_LOCALES, resolve_locale
from llm_reliability_analytics.main import app
from llm_reliability_analytics.reporting.markdown import append_job_context, render_markdown_report
from llm_reliability_analytics.workflow.service import run_batch_workflow, run_report_workflow


@pytest.mark.parametrize(
    "accept_language,lang,expected",
    [
        (None, None, "en"),
        ("", None, "en"),
        ("en-US", None, "en"),
        ("ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7", None, "ru"),
        ("en;q=0.9,ru;q=0.5", None, "en"),
        ("fr-FR,de;q=0.9,ru;q=0.5", None, "ru"),
        ("en-US,en;q=0.9", "ru", "ru"),
        ("en-US,en;q=0.9", "RU-ru", "ru"),
        ("ru-RU,ru;q=0.9", "en", "en"),
        ("ru;q=0,en;q=0.5", None, "en"),
        ("fr-FR,es;q=0.8", None, "en"),
        ("ru;q=invalid", None, "en"),
        (None, "fr", "en"),
        ("ru-RU", "invalid", "ru"),
    ],
)
def test_resolve_locale(accept_language: str | None, lang: str | None, expected: str) -> None:
    assert SUPPORTED_LOCALES == ("en", "ru")
    assert DEFAULT_LOCALE == "en"
    assert resolve_locale(accept_language=accept_language, lang=lang) == expected


def test_evaluation_job_options_localization_preserves_machine_fields(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(tmp_path / "i18n_options.duckdb"))
    client = TestClient(app)

    en_res = client.get("/evaluation-jobs/options")
    ru_header_res = client.get("/evaluation-jobs/options", headers={"Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8"})
    ru_query_res = client.get("/evaluation-jobs/options?lang=ru")

    assert en_res.status_code == 200
    assert ru_header_res.status_code == 200
    assert ru_query_res.status_code == 200
    assert en_res.headers["content-language"] == "en"
    assert ru_header_res.headers["content-language"] == "ru"
    assert ru_query_res.headers["content-language"] == "ru"

    en_payload = en_res.json()
    ru_payload = ru_header_res.json()
    assert en_payload["locale"] == "en"
    assert ru_payload["locale"] == "ru"
    assert ru_query_res.json()["datasets"] == ru_payload["datasets"]
    assert en_payload["supported_locales"] == ["en", "ru"]

    en_datasets = en_payload["datasets"]
    ru_datasets = ru_payload["datasets"]
    assert len(en_datasets) == len(ru_datasets) == 6
    for en_item, ru_item in zip(en_datasets, ru_datasets, strict=True):
        assert en_item["id"] == ru_item["id"]
        assert en_item["input_path"] == ru_item["input_path"]
        assert en_item["dataset_version"] == ru_item["dataset_version"]
        assert en_item["evaluation_mode"] == ru_item["evaluation_mode"]
        assert en_item["label"] != ru_item["label"]


def test_markdown_report_and_job_context_localization(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(tmp_path / "i18n_markdown.duckdb"))
    run_result = run_batch_workflow(
        input_path="sample_test_cases.jsonl",
        run_name="i18n-report-run",
        model_name="mock-baseline",
        dataset_version="v1",
        mode="deterministic",
        seed=42,
        limit=4,
        repeats_per_case=2,
    )
    report_result = run_report_workflow(run_result.run_id)
    job_meta = {
        "job_id": "job-123",
        "status": "completed",
        "linked_run_id": run_result.run_id,
        "provider": "mock",
        "model_name": "mock-baseline",
        "input_path": "data/raw/sample_test_cases.jsonl",
        "dataset_version": "v1",
        "evaluation_mode": "regression",
        "oracle_profile": "default",
        "submitted_by": "Analyst",
        "project_name": "Demo",
    }

    en_md = append_job_context(render_markdown_report(report_result, locale="en"), job_meta, locale="en")
    ru_md = append_job_context(render_markdown_report(report_result, locale="ru"), job_meta, locale="ru")

    for heading in (
        "# LLM Reliability Report",
        "## Summary",
        "## Metrics",
        "## Measurement Notes",
        "## Pass Rate by Category",
        "## Failure Types",
        "## Latency",
        "## Findings",
        "## Job Context",
    ):
        assert heading in en_md, heading

    for heading in (
        "# Отчёт о надёжности LLM",
        "## Краткое резюме",
        "## Основные метрики",
        "## Область измерения",
        "## Разбивка по категориям",
        "## Типы ошибок",
        "## Сводка задержек",
        "## Выводы",
        "## Контекст задачи",
    ):
        assert heading in ru_md, heading

    assert "| Метрика | Значение |" in ru_md
    assert "- ID задачи: job-123" in ru_md
    assert "Analyst" in ru_md
    assert "Demo" in ru_md


def test_report_endpoints_honor_locale_header_and_query(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("LLM_RELIABILITY_DB_PATH", str(tmp_path / "i18n_report_api.duckdb"))
    with TestClient(app) as client:
        job = client.post(
            "/evaluation-jobs",
            json={"model_name": "mock-baseline", "limit": 2, "repeat_count": 1, "project_name": "Demo"},
        ).json()
        job_id = job["job_id"]
        assert client.post(f"/evaluation-jobs/{job_id}/run?wait=true").status_code == 200

        for endpoint in ("report", "client-report"):
            en_res = client.get(f"/evaluation-jobs/{job_id}/{endpoint}")
            ru_res = client.get(
                f"/evaluation-jobs/{job_id}/{endpoint}",
                headers={"Accept-Language": "ru-RU,ru;q=0.9"},
            )
            ru_query_res = client.get(f"/evaluation-jobs/{job_id}/{endpoint}?lang=ru")

            assert en_res.status_code == 200
            assert ru_res.status_code == 200
            assert ru_query_res.status_code == 200
            assert en_res.headers["content-language"] == "en"
            assert ru_res.headers["content-language"] == "ru"
            assert ru_query_res.headers["content-language"] == "ru"
            assert "## Job Context" in en_res.json()["markdown_report"]
            assert "## Контекст задачи" in ru_res.json()["markdown_report"]
            assert "# Отчёт о надёжности LLM" in ru_query_res.json()["markdown_report"]
