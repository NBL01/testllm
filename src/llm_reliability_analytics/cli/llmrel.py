"""`llmrel`: serve the API, run a configured evaluation as a CI gate, or import traces (exit codes in docs/MVP_RUNBOOK.md)."""

from __future__ import annotations

import argparse
import json
import os
import sys
import xml.etree.ElementTree as ET
from contextlib import nullcontext
from pathlib import Path
from typing import Any

from llm_reliability_analytics.analytics.comparison import compare_runs, eligibility, json_object, run_differences
from llm_reliability_analytics.analytics.reliability import compute_reliability_report
from llm_reliability_analytics.api.local_only import ALLOWED_HOSTS_ENV, LOCAL_HOSTS
from llm_reliability_analytics.ingestion.config_loader import CONFIG_ENV, ConfigError, load_config
from llm_reliability_analytics.ingestion.otlp_json import import_traces
from llm_reliability_analytics.models.config import DatasetConfig, RunConfig, TargetConfig
from llm_reliability_analytics.models.domain import TestResult
from llm_reliability_analytics.reporting.markdown import append_job_context, render_markdown_report
from llm_reliability_analytics.workflow.evaluation_jobs import (
    EmptyDatasetError,
    EvaluationJobCreate,
    RecorderAddressError,
    create_job,
    get_run_evidence,
    recorder_server,
    run_job,
)
from llm_reliability_analytics.workflow.service import run_report_workflow
from llm_reliability_analytics.workflow.studies import StudyCandidate, StudyCreate, create_study, get_study

SCHEMA_VERSION = 1
EXIT_REGRESSION, EXIT_INTERRUPTED, EXIT_RUNTIME, EXIT_USAGE, EXIT_EMPTY = 1, 2, 3, 4, 5


class _Parser(argparse.ArgumentParser):
    def error(self, message: str):
        self.print_usage(sys.stderr)
        self.exit(EXIT_USAGE, f"{self.prog}: error: {message}\n")


class _Exit(Exception):
    def __init__(self, code: int, reason: str):
        super().__init__(reason)
        self.code, self.reason = code, reason


def build_parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="llmrel", description="LLM reliability tester.")
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="Start the API server.")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument("--config", type=Path, help="llmrel.yaml whose targets the API serves (sets LLM_RELIABILITY_CONFIG).")
    run = commands.add_parser("run", help="Run one evaluation job and gate on the result.")
    run.add_argument("--config", required=True, type=Path, help="llmrel.yaml (see `llmrel schema`).")
    run.add_argument("--target", help="Target id. Omitted with two or more targets: compare them all and print a recommendation.")
    run.add_argument("--dataset", help="Dataset id; may be omitted when the config has one dataset.")
    run.add_argument("--out", required=True, type=Path, help="Where to write run.json.")
    run.add_argument("--db", type=Path, help="DuckDB file (default: llmrel.duckdb next to the config file).")
    run.add_argument("--baseline", type=Path, help="run.json of an earlier run to compare against.")
    run.add_argument("--junit", type=Path)
    run.add_argument("--summary-md", type=Path)
    run.add_argument("--min-pass-rate", type=float)
    run.add_argument("--min-effect", type=float, default=0.10)
    run.add_argument("--fail-on-inconclusive", action="store_true")
    run.add_argument("--recorder-port", type=int, default=8000, help="Where targets with recorder_upstream or telemetry_wait reach the tester (default: 8000).")
    run.add_argument("--recorder-host", default="127.0.0.1")
    traces = commands.add_parser("import-traces", help="Turn an OTLP-JSON trace export into draft test cases.")
    traces.add_argument("file", type=Path, help="OTLP-JSON document, or the Collector file exporter's JSONL.")
    traces.add_argument("--out", required=True, type=Path, help="New JSONL dataset to write; an existing file is never overwritten.")
    traces.add_argument("--dataset-version", default="traces-0.01")
    commands.add_parser("schema", help="Print the JSON Schema of llmrel.yaml.")
    return parser


def _select(items: list[Any], wanted: str | None, kind: str) -> Any:
    if not items:
        raise _Exit(EXIT_USAGE, f"the config lists no {kind}s; add one under {kind}s:")
    if wanted is None and len(items) == 1:
        return items[0]
    for item in items:
        if item.id == wanted:
            return item
    why = f"unknown {kind} '{wanted}'" if wanted else f"--{kind} is required"
    raise _Exit(EXIT_USAGE, f"{why}; available: {', '.join(item.id for item in items)}")


def _job_payload(target: TargetConfig, dataset: DatasetConfig) -> EvaluationJobCreate:
    return EvaluationJobCreate(input_path=dataset.path, dataset_version=dataset.version, limit=dataset.limit, target_id=target.id)


def _load_json(path: Path, what: str) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise _Exit(EXIT_USAGE, f"cannot read {what} {path}: {exc}") from exc


def _load_baseline(path: Path) -> tuple[dict[str, Any], list[TestResult]]:
    data = _load_json(path, "baseline")
    try:
        if data["schema_version"] != SCHEMA_VERSION:
            raise ValueError(f"unsupported schema_version {data['schema_version']}")
        return data["run"], [TestResult.model_validate(item) for item in data["results"]]
    except (KeyError, TypeError, ValueError) as exc:
        raise _Exit(EXIT_USAGE, f"baseline {path} is not a valid run.json: {exc}") from exc


def _gate(name: str, status: str, message: str) -> dict[str, str]:
    return {"name": name, "status": status, "message": message}


def _pass_rate_gate(report, minimum: float) -> dict[str, str]:
    low, high = report.pass_rate_ci_low, report.pass_rate_ci_high
    interval = "" if low is None or high is None else f" (95% CI {low:.3f}-{high:.3f})"
    text = f"pass rate {report.accuracy:.3f}{interval} vs minimum {minimum:.3f}"
    return _gate("min-pass-rate", "failed" if report.accuracy < minimum else "passed", text)


def _baseline_gate(comparison: dict[str, Any], fail_on_inconclusive: bool) -> dict[str, str]:
    sig, paired, failed = (comparison[key] for key in ("statistical_significance", "paired_difference", "failed_calls"))
    verdict = sig["verdict"]
    if failed and "regressed" in (failed["verdict_counted"], failed["verdict_left_out"]):
        verdict = "regressed"  # a server that stops answering must not pass the gate
    text = f"{verdict}: {sig['regressed_cases']} cases worse, {sig['improved_cases']} better, sign test p={sig['p_value']}"
    if paired:
        interval = (f"at most {paired['ci_high']:.3f} in either direction, 95%" if paired["bound_only"]
                    else f"95% CI {paired['ci_low']:+.3f} to {paired['ci_high']:+.3f}")
        text += f", mean difference {paired['mean']:+.3f} ({interval})"
    if failed:
        text += (f"; {failed['cases']} cases had failed calls (baseline {failed['baseline']}, candidate {failed['candidate']}): "
                 f"{failed['verdict_counted']} with these cases, {failed['verdict_left_out']} without them")
    if verdict == "inconclusive" and paired and paired["cases_needed"] > paired["cases"]:
        text += (f"; {paired['cases']} cases can show a drop of about {paired['mde']:.0%} or more, "
                 f"{paired['min_effect']:.0%} needs about {paired['cases_needed']} cases")
    if verdict == "regressed":
        return _gate("baseline-regression", "failed", text)
    if verdict == "inconclusive":
        return _gate("baseline-regression", "failed" if fail_on_inconclusive else "inconclusive", text)
    return _gate("baseline-regression", "passed", text)


def _write_junit(path: Path, gates: list[dict[str, str]]) -> None:
    counts = {status: sum(g["status"] == status for g in gates) for status in ("failed", "error", "inconclusive")}
    suite = ET.Element("testsuite", name="llmrel", tests=str(len(gates)), failures=str(counts["failed"]),
                       errors=str(counts["error"]), skipped=str(counts["inconclusive"]))
    for gate in gates:
        case = ET.SubElement(suite, "testcase", classname="llmrel", name=gate["name"])
        message = gate["message"]
        if gate["status"] == "failed":
            ET.SubElement(case, "failure", message=message).text = message
        elif gate["status"] == "error":
            ET.SubElement(case, "error", message=message).text = message
        elif gate["status"] == "inconclusive":
            ET.SubElement(case, "skipped", message=f"inconclusive: {message}")
        if gate["status"] != "passed":
            ET.SubElement(case, "system-out").text = message
    ET.indent(suite)
    path.parent.mkdir(parents=True, exist_ok=True)
    ET.ElementTree(suite).write(path, encoding="utf-8", xml_declaration=True)


def _decide(gates: list[dict[str, str]]) -> tuple[int, str]:
    failed = [g for g in gates if g["status"] == "failed"]
    if failed:
        return EXIT_REGRESSION, "; ".join(f"{g['name']}: {g['message']}" for g in failed)
    inconclusive = [g for g in gates if g["status"] == "inconclusive"]
    if inconclusive:
        return 0, "inconclusive, not failing: " + "; ".join(g["message"] for g in inconclusive)
    return 0, "all gates passed"


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")


def _use_config(args: argparse.Namespace) -> None:
    os.environ[CONFIG_ENV] = str(args.config.resolve())
    os.environ["LLM_RELIABILITY_DB_PATH"] = str(args.db or args.config.resolve().parent / "llmrel.duckdb")


def _execute_study(args: argparse.Namespace, config: RunConfig) -> int:
    """Every configured target on one dataset; reports the recommendation instead of gating."""
    gates = {"--baseline": args.baseline, "--junit": args.junit, "--summary-md": args.summary_md,
             "--min-pass-rate": args.min_pass_rate, "--fail-on-inconclusive": args.fail_on_inconclusive or None}
    used = [flag for flag, value in gates.items() if value is not None]
    if used:
        raise _Exit(EXIT_USAGE, f"{', '.join(used)} needs --target; available: {', '.join(item.id for item in config.targets)}")
    dataset = _select(config.datasets, args.dataset, "dataset")
    _use_config(args)
    try:
        study = create_study(StudyCreate(input_path=dataset.path, dataset_version=dataset.version, limit=dataset.limit,
                                         candidates=[StudyCandidate(target_id=item.id) for item in config.targets]))
    except EmptyDatasetError as exc:
        raise _Exit(EXIT_EMPTY, str(exc)) from exc
    except ValueError as exc:
        raise _Exit(EXIT_USAGE, f"study rejected: {exc}") from exc
    failures = []
    for job in study.jobs:
        try:
            run_job(job.job_id)
        except Exception as exc:  # noqa: BLE001 - run_job persisted the failure; the other candidates still run
            failures.append(f"{job.label}: {exc}")
    study = get_study(study.study_id)
    _write_json(args.out, {"schema_version": SCHEMA_VERSION, "study": study.model_dump(mode="json")})
    labels = {job.job_id: job.label for job in study.jobs}
    if study.recommendation:
        verdict = study.recommendation
        print(f"llmrel: {verdict['verdict']}{' (preview: fewer than 30 cases)' if verdict['preview'] else ''}")
        for row in verdict["ranking"]:
            print(f"  {row['rank']}. {labels[row['id']]}: pass rate {row['pass_rate']:.3f}, {row['standing']}"
                  + (f", adjusted p={row['adjusted_p']:.3g}" if row["adjusted_p"] is not None else ""))
    if failures or study.issues:
        raise _Exit(EXIT_RUNTIME, "; ".join([*failures, *study.issues]))
    return 0


def _execute(args: argparse.Namespace) -> int:
    try:
        config = load_config(args.config)
    except ConfigError as exc:
        raise _Exit(EXIT_USAGE, str(exc)) from exc
    recorded = any(target.recorder_upstream or target.telemetry_wait for target in config.targets if args.target in (None, target.id))
    try:
        with recorder_server(args.recorder_host, args.recorder_port) if recorded else nullcontext():
            return _execute_config(args, config)
    except RecorderAddressError as exc:
        raise _Exit(EXIT_USAGE, str(exc)) from exc


def _execute_config(args: argparse.Namespace, config: RunConfig) -> int:
    if args.target is None and len(config.targets) > 1:
        return _execute_study(args, config)
    dataset = _select(config.datasets, args.dataset, "dataset")
    payload = _job_payload(_select(config.targets, args.target, "target"), dataset)
    if not 0 < args.min_effect < 1 or (args.min_pass_rate is not None and not 0 <= args.min_pass_rate <= 1):
        raise _Exit(EXIT_USAGE, "--min-effect must be in (0, 1) and --min-pass-rate in [0, 1].")
    baseline = _load_baseline(args.baseline) if args.baseline else None

    _use_config(args)
    try:
        job = create_job(payload)
    except EmptyDatasetError as exc:
        raise _Exit(EXIT_EMPTY, str(exc)) from exc
    except ValueError as exc:
        raise _Exit(EXIT_USAGE, f"job rejected: {exc}") from exc
    try:
        job = run_job(job.job_id).job
    # Ponytail: an interrupted job stays `running` in the CLI database; API startup recovery marks it failed.
    except Exception as exc:  # noqa: BLE001 - run_job already persisted the failure on the job
        raise _Exit(EXIT_RUNTIME, f"run failed: {exc}") from exc
    if job.status != "completed":
        raise _Exit(EXIT_RUNTIME, f"run ended {job.status}: {job.failure_reason or 'no reason recorded'}")

    run_row, results = get_run_evidence(job.linked_run_id)
    if not results:
        raise _Exit(EXIT_EMPTY, "run produced no results")
    run_row["metadata"] = json_object(run_row["metadata"])
    run_report = run_report_workflow(job.linked_run_id)

    quarantined = sorted(set(dataset.quarantine) & {row.test_case_id for row in results})
    unknown = sorted(set(dataset.quarantine) - set(quarantined))
    if unknown:
        print(f"llmrel: warning: quarantined ids not in this run: {', '.join(unknown)}", file=sys.stderr)
    gated = [row for row in results if row.test_case_id not in quarantined]
    if not gated:
        raise _Exit(EXIT_EMPTY, "every case is quarantined")

    gates: list[dict[str, str]] = []
    comparison = None
    if args.min_pass_rate is not None:
        gates.append(_pass_rate_gate(compute_reliability_report(gated), args.min_pass_rate))
    if baseline:
        verdict = eligibility({"baseline": baseline[0], "candidate": run_row},
                              {"baseline": baseline[1], "candidate": results})
        comparison = {"eligibility": verdict, "differences": run_differences(baseline[0], run_row), "case_changes": None, "statistical_significance": None,
                      "paired_difference": None, "failed_calls": None}
        if verdict["eligible"]:
            comparison.update(compare_runs([row for row in baseline[1] if row.test_case_id not in quarantined], gated, args.min_effect))
            gates.append(_baseline_gate(comparison, args.fail_on_inconclusive))
        else:
            gates.append(_gate("baseline-regression", "error", "baseline not eligible: " + "; ".join(verdict["issues"])
                               + ". Use the run.json of a good run with these settings and this version of llmrel."))
    if not gates:
        gates.append(_gate("run-completed", "passed", "run completed; no gates configured"))
    if quarantined:
        gates = [{**gate, "message": f"{gate['message']} ({len(quarantined)} quarantined cases left out)"} for gate in gates]

    if any(g["status"] == "error" for g in gates):
        code, reason = EXIT_USAGE, next(g["message"] for g in gates if g["status"] == "error")
    else:
        code, reason = _decide(gates)
    _write_json(args.out, {
        "schema_version": SCHEMA_VERSION,
        "job": job.model_dump(mode="json", exclude={"dataset_snapshot"}),
        "run": run_row,
        "results": [row.model_dump(mode="json") for row in results],
        "report": run_report.report.model_dump(mode="json"),
        "quarantined": quarantined,
        "comparison": comparison,
        "decision": {"exit_code": code, "reason": reason},
    })
    if args.junit:
        _write_junit(args.junit, gates)
    if args.summary_md:
        lines = [f"# Gate decision: exit {code}", "", reason, ""]
        lines += [f"- {g['name']} ({g['status']}): {g['message']}" for g in gates] + [""]
        if comparison:
            changed = ", ".join(item["name"] for item in comparison["differences"])
            lines += [f"Changed since the baseline: {changed or 'nothing that is recorded'}", ""]
        args.summary_md.parent.mkdir(parents=True, exist_ok=True)
        args.summary_md.write_text("\n".join(lines) + append_job_context(render_markdown_report(run_report), job),
                                   encoding="utf-8")
    print(f"llmrel: exit {code}: {reason}", file=sys.stderr if code else sys.stdout)
    return code


def _run(args: argparse.Namespace) -> int:
    try:
        return _execute(args)
    except (_Exit, KeyboardInterrupt) as exc:
        code, reason = (exc.code, exc.reason) if isinstance(exc, _Exit) else (EXIT_INTERRUPTED, "interrupted")
        if args.junit:
            _write_junit(args.junit, [_gate("run-completed", "error", reason)])
        print(f"llmrel: exit {code}: {reason}", file=sys.stderr)
        return code


def _import_traces(args: argparse.Namespace) -> int:
    try:
        result = import_traces(args.file, args.dataset_version)
        for item in result.skipped:
            print(f"llmrel: skipped {item.ref}: {item.reason}", file=sys.stderr)
        if not result.cases:
            print(f"llmrel: exit {EXIT_EMPTY}: no usable LLM spans ({result.other_spans} other spans)", file=sys.stderr)
            return EXIT_EMPTY
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with args.out.open("x", encoding="utf-8") as handle:
            handle.writelines(case.model_dump_json(exclude_none=True) + "\n" for case in result.cases)
    except (OSError, ValueError) as exc:
        print(f"llmrel: exit {EXIT_USAGE}: {exc}", file=sys.stderr)
        return EXIT_USAGE
    print(f"llmrel: {len(result.cases)} draft cases in {args.out} ({len(result.skipped)} skipped, {result.duplicates} duplicates, "
          f"{result.other_spans} other spans). Review each answer and oracle_type, then set status to approved.")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "serve":
        import uvicorn

        if args.config:
            try:
                load_config(args.config)
            except ConfigError as exc:
                print(f"llmrel: exit {EXIT_USAGE}: {exc}", file=sys.stderr)
                return EXIT_USAGE
            os.environ[CONFIG_ENV] = str(args.config.resolve())
        if args.host not in LOCAL_HOSTS:
            os.environ[ALLOWED_HOSTS_ENV] = f"{os.getenv(ALLOWED_HOSTS_ENV, '')},{args.host}"
            print(f"llmrel: warning: there is no login, so everyone who can reach {args.host}:{args.port} can read and change the tester's data",
                  file=sys.stderr)
        uvicorn.run("llm_reliability_analytics.main:app", host=args.host, port=args.port)
        return 0
    if args.command == "import-traces":
        return _import_traces(args)
    if args.command == "schema":
        print(json.dumps(RunConfig.model_json_schema(), indent=2))
        return 0
    return _run(args)


if __name__ == "__main__":
    raise SystemExit(main())
