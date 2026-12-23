from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone
from html import escape
import re
from typing import Any, TYPE_CHECKING

from pydantic import BaseModel

from llm_reliability_analytics.analytics.reliability import ReliabilityReport
from llm_reliability_analytics.i18n import DEFAULT_LOCALE, normalize_locale
if TYPE_CHECKING:
    from llm_reliability_analytics.workflow.service import RunReportResult


def render_markdown_report(run_report: RunReportResult, locale: str = DEFAULT_LOCALE) -> str:
    """Render the run report shared by the client export and the batch CLI."""
    active_locale = normalize_locale(locale)
    report = run_report.report
    run = run_report.run
    if active_locale == "ru":
        lines = [
            "# Отчёт о надёжности LLM", "",
            f"- ID запуска: `{run_report.run_id}`",
            f"- Версия датасета: `{run['dataset_version']}`",
            f"- Провайдер: {_markdown_text(run['provider'] or 'неизвестно')}",
            f"- Модель: {_markdown_text(run['model_name'] or 'неизвестно')}",
            f"- Режим выполнения: {_markdown_text(run['mode'] or 'mock')}",
            f"- Режим оценки: {_markdown_text(run['evaluation_mode'] or 'regression')}",
            f"- Число повторов: {run['repeat_count'] or 1}",
            f"- Сформировано (UTC): `{_utc_now_iso()}`",
            "", "## Краткое резюме", "", _build_executive_summary(report, active_locale),
            "", "## Основные метрики", "", *_build_core_metrics_table(report, active_locale),
            "", "## Область измерения", "", *(f"- {note}" for note in report.measurement_notes),
            "", "## Разбивка по категориям", "", *_build_category_breakdown(report, active_locale),
            "", "## Типы ошибок", "", *_build_error_breakdown(report, active_locale),
            "", "## Нестабильные кейсы", "", *_build_flaky_cases(report, active_locale),
            "", "## Сводка задержек", "", *_build_latency_summary(report, active_locale),
            "", "## Выводы", "", *_build_findings(report, active_locale),
        ]
        return "\n".join(lines).strip() + "\n"

    lines = [
        "# LLM Reliability Report", "",
        f"- Run ID: `{run_report.run_id}`",
        f"- Dataset Version: `{run['dataset_version']}`",
        f"- Provider: {_markdown_text(run['provider'] or 'unknown')}",
        f"- Model: {_markdown_text(run['model_name'] or 'unknown')}",
        f"- Execution Mode: {_markdown_text(run['mode'] or 'mock')}",
        f"- Evaluation Mode: {_markdown_text(run['evaluation_mode'] or 'regression')}",
        f"- Repeat Count: {run['repeat_count'] or 1}",
        f"- Generated At (UTC): `{_utc_now_iso()}`",
        "", "## Summary", "", _build_executive_summary(report),
        "", "## Metrics", "", *_build_core_metrics_table(report),
        "", "## Measurement Notes", "", *(f"- {note}" for note in report.measurement_notes),
        "", "## Pass Rate by Category", "", *_build_category_breakdown(report),
        "", "## Failure Types", "", *_build_error_breakdown(report),
        "", "## Unstable Cases", "", *_build_flaky_cases(report),
        "", "## Latency", "", *_build_latency_summary(report),
        "", "## Findings", "", *_build_findings(report),
    ]
    return "\n".join(lines).strip() + "\n"


def append_job_context(
    markdown: str,
    job: BaseModel | Mapping[str, Any],
    locale: str = DEFAULT_LOCALE,
) -> str:
    """Append job metadata without importing the job workflow or mutating input."""
    active_locale = normalize_locale(locale)
    values = job.model_dump() if isinstance(job, BaseModel) else job
    if active_locale == "ru":
        fields = (
            ("job_id", "ID задачи"), ("status", "Статус"), ("linked_run_id", "ID связанного запуска"),
            ("provider", "Провайдер"), ("model_name", "Модель"), ("input_path", "Путь к датасету"),
            ("dataset_version", "Версия датасета"), ("evaluation_mode", "Режим оценки"),
            ("dataset_sha256", "SHA-256 зафиксированного датасета"), ("source_job_id", "ID исходной задачи"),
            ("oracle_profile", "Профиль оракула"), ("temperature", "Температура"),
            ("max_output_tokens", "Макс. токенов ответа"), ("repeat_count", "Настроенное число повторов"),
            ("timeout_seconds", "Таймаут (сек)"), ("limit", "Лимит кейсов"),
            ("notes", "Заметки"),
        )
        lines = [markdown.rstrip(), "", "## Контекст задачи", ""]
        for key, label in fields:
            value = values.get(key)
            lines.append(f"- {label}: {_markdown_text(value) if value is not None and value != '' else 'не указано'}")
        lines += _setting_lines(values, "Настройка")
        lines.append("- Семантика профиля оракула: оценка определяется датасетом по типу оракула и input_config каждого кейса; "
                     "профиль задачи — это метка, а не переопределение оценки.")
        return "\n".join(lines) + "\n"

    fields = (
        ("job_id", "Job ID"), ("status", "Status"), ("linked_run_id", "Linked Run ID"),
        ("provider", "Provider"), ("model_name", "Model"), ("input_path", "Dataset Path"),
        ("dataset_version", "Dataset Version"), ("evaluation_mode", "Evaluation Mode"),
        ("dataset_sha256", "Frozen Dataset SHA-256"), ("source_job_id", "Source Job ID"),
        ("oracle_profile", "Oracle Profile"), ("temperature", "Temperature"),
        ("max_output_tokens", "Max Output Tokens"), ("repeat_count", "Configured Repeat Count"),
        ("timeout_seconds", "Timeout Seconds"), ("limit", "Case Limit"),
        ("notes", "Notes"),
    )
    lines = [markdown.rstrip(), "", "## Job Context", ""]
    for key, label in fields:
        value = values.get(key)
        lines.append(f"- {label}: {_markdown_text(value) if value is not None and value != '' else 'not recorded'}")
    lines += _setting_lines(values, "Setting")
    lines.append("- Oracle Profile Semantics: scoring is dataset-defined by each case's oracle type and input_config; "
                 "the job profile is a label, not a scoring override.")
    return "\n".join(lines) + "\n"


def _setting_lines(values: Mapping[str, Any], label: str) -> list[str]:
    return [f"- {label} `{name}`: {_markdown_text(value)}" for name, value in (values.get("settings") or {}).items() if value != ""]


def _markdown_text(value: Any) -> str:
    text = escape(str(value), quote=True)
    text = re.sub(r"([\\`*_{}\[\]()#|~])", r"\\\1", text)
    return text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "<br>")


def _build_executive_summary(report: ReliabilityReport, locale: str = DEFAULT_LOCALE) -> str:
    if locale == "ru":
        return (
            f"В этом запуске оценено **{report.total_test_cases}** попыток по "
            f"**{report.unique_test_cases}** уникальным тест-кейсам, доля успешных ответов составила **{_pct(report.accuracy)}**. "
            + (f"**{_pct(report.pass_hat_k)}** кейсов прошли все {report.repeat_k} попыток (pass^{report.repeat_k}), и "
               f"**{_pct(report.pass_at_k)}** прошли хотя бы раз (pass@{report.repeat_k})."
               if report.pass_hat_k is not None and report.pass_at_k is not None
               else "Стабильность между повторами не измерялась (нужно не менее 2 одинаковых попыток на кейс).")
        )
    return (
        f"This run evaluated **{report.total_test_cases}** attempts across "
        f"**{report.unique_test_cases}** unique test cases and reached a **{_pct(report.accuracy)}** pass rate. "
        + (f"**{_pct(report.pass_hat_k)}** of cases passed all {report.repeat_k} attempts (pass^{report.repeat_k}) and "
           f"**{_pct(report.pass_at_k)}** passed at least once (pass@{report.repeat_k})."
           if report.pass_hat_k is not None and report.pass_at_k is not None
           else "Consistency across repeats was not measured (cases need the same 2+ attempts).")
    )


def _build_core_metrics_table(report: ReliabilityReport, locale: str = DEFAULT_LOCALE) -> list[str]:
    if locale == "ru":
        return [
            "| Метрика | Значение |",
            "| --- | ---: |",
            f"| Попытки | {report.total_test_cases} |",
            f"| Уникальные тест-кейсы | {report.unique_test_cases} |",
            f"| Успешные / проваленные попытки | {report.passed} / {report.failed} |",
            f"| Доля успешных ответов | {_pct(report.accuracy)} |",
            f"| pass^k: кейсы, прошедшие все попытки | {_optional_pct(report.pass_hat_k, report.repeat_k, locale)} |",
            f"| pass@k: кейсы, прошедшие хотя бы раз | {_optional_pct(report.pass_at_k, report.repeat_k, locale)} |",
            f"| Доля успешных по JSON-схеме | {'не измерялось (нет попыток json_schema)' if report.schema_pass_rate is None else _pct(report.schema_pass_rate)} |",
            f"| Задержка p50 / p95 | {report.p50_latency_ms:.2f} / {report.p95_latency_ms:.2f} мс |",
        ]
    return [
        "| Metric | Value |",
        "| --- | ---: |",
        f"| Attempts | {report.total_test_cases} |",
        f"| Unique test cases | {report.unique_test_cases} |",
        f"| Passed / failed attempts | {report.passed} / {report.failed} |",
        f"| Pass rate | {_pct(report.accuracy)} |",
        f"| pass^k: cases passing all attempts | {_optional_pct(report.pass_hat_k, report.repeat_k)} |",
        f"| pass@k: cases passing at least once | {_optional_pct(report.pass_at_k, report.repeat_k)} |",
        f"| Schema-only pass rate | {'not measured (no json_schema attempts)' if report.schema_pass_rate is None else _pct(report.schema_pass_rate)} |",
        f"| Latency p50 / p95 | {report.p50_latency_ms:.2f} / {report.p95_latency_ms:.2f} ms |",
    ]


def _optional_pct(value: float | None, k: int | None, locale: str = DEFAULT_LOCALE) -> str:
    if value is None:
        return (
            "не измерялось (нужно не менее 2 одинаковых попыток на кейс)"
            if locale == "ru"
            else "not measured (needs the same 2+ attempts per case)"
        )
    return f"{_pct(value)} (k={k})"


def _build_category_breakdown(report: ReliabilityReport, locale: str = DEFAULT_LOCALE) -> list[str]:
    if not report.category_reports:
        return ["Данные по категориям отсутствуют." if locale == "ru" else "No category-level data available."]
    header = (
        "| Категория | Попытки | Успешно | Ошибки | Доля успешных | Средняя задержка (мс) |"
        if locale == "ru"
        else "| Category | Attempts | Passed | Failed | Pass rate | Avg latency (ms) |"
    )
    lines = [header, "| --- | ---: | ---: | ---: | ---: | ---: |"]
    for item in sorted(report.category_reports, key=lambda item: (item.accuracy, -item.failed, item.category)):
        lines.append(f"| {_markdown_text(item.category)} | {item.total_test_cases} | {item.passed} | "
                     f"{item.failed} | {_pct(item.accuracy)} | {item.average_latency_ms:.2f} |")
    return lines


def _build_error_breakdown(report: ReliabilityReport, locale: str = DEFAULT_LOCALE) -> list[str]:
    if not report.error_distribution:
        return ["В этом запуске ошибки не зафиксированы." if locale == "ru" else "No failure types were recorded in this run."]
    header = (
        "| Тип ошибки | Попытки | Доля попыток |"
        if locale == "ru"
        else "| Failure type | Attempts | Share of attempts |"
    )
    lines = [header, "| --- | ---: | ---: |"]
    for error_type, count in sorted(report.error_distribution.items(), key=lambda item: (-item[1], item[0])):
        lines.append(f"| {_markdown_text(error_type)} | {count} | {_pct(count / report.total_test_cases if report.total_test_cases else 0.0)} |")
    return lines


def _build_flaky_cases(report: ReliabilityReport, locale: str = DEFAULT_LOCALE) -> list[str]:
    if not report.flaky_cases and report.repeat_k is None:
        return [_optional_pct(None, None, locale).capitalize()]
    if not report.flaky_cases:
        return ["Нет кейсов, которые прошли одни повторы и провалили другие." if locale == "ru"
                else "No case passed some repeats and failed others."]
    header = ("| Кейс | Категория | Успешные попытки | Доля расхождений |" if locale == "ru"
              else "| Case | Category | Passed attempts | Flip rate |")
    return [header, "| --- | --- | ---: | ---: |", *(
        f"| {_markdown_text(item.test_case_id)} | {_markdown_text(item.category)} | {item.passed}/{item.attempts} | {_pct(item.flip_rate)} |"
        for item in report.flaky_cases)]


def _build_latency_summary(report: ReliabilityReport, locale: str = DEFAULT_LOCALE) -> list[str]:
    if locale == "ru":
        return [
            f"- Среднее / p50 / p95: **{report.average_latency_ms:.2f} / {report.p50_latency_ms:.2f} / {report.p95_latency_ms:.2f} мс**",
            "- Источники (число попыток): " + (
                ", ".join(f"{source}: {count}" for source, count in sorted(report.latency_sources.items())) or "не измерялось"),
        ]
    return [
        f"- Mean / p50 / p95: **{report.average_latency_ms:.2f} / {report.p50_latency_ms:.2f} / {report.p95_latency_ms:.2f} ms**",
        "- Sources (attempt counts): " + (
            ", ".join(f"{source}: {count}" for source, count in sorted(report.latency_sources.items())) or "not measured"),
    ]


def _build_findings(report: ReliabilityReport, locale: str = DEFAULT_LOCALE) -> list[str]:
    if not report.total_test_cases:
        return ["- Попытки не зафиксированы." if locale == "ru" else "- No attempts were recorded."]
    weakest = min(report.category_reports, key=lambda item: (item.accuracy, -item.failed), default=None)
    top_error = max(report.error_distribution.items(), key=lambda item: item[1], default=None)
    if locale == "ru":
        return [
            f"- Самая слабая категория: **{_markdown_text(weakest.category)}** ({_pct(weakest.accuracy)} успешных)." if weakest else "- Категории не зафиксированы.",
            f"- Самый частый тип ошибки: **{_markdown_text(top_error[0])}** ({top_error[1]} попыток)." if top_error else "- Ошибки не зафиксированы.",
        ]
    return [
        f"- Weakest category: **{_markdown_text(weakest.category)}** ({_pct(weakest.accuracy)} pass rate)." if weakest else "- No categories recorded.",
        f"- Most frequent failure type: **{_markdown_text(top_error[0])}** ({top_error[1]} attempts)." if top_error else "- No failures recorded.",
    ]


def _pct(value: float) -> str:
    return f"{value * 100:.2f}%"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()
