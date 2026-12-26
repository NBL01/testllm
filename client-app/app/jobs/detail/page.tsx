"use client";

import { Suspense, useEffect, useRef, useState, type ReactNode } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import {
  cancelJob, duplicateJob, getJob, getJobClientReport, getJobFailedCases, getJobFailedCasesCsv,
  getJobOptions, getJobReport, getJobSummary, getJobTraces, retryJob, runJob
} from "@/lib/api";
import { saveDownload, saveJsonLines } from "@/lib/apiClient";
import { useRemoteResource } from "@/lib/useRemoteResource";
import { formatConfidenceInterval, formatDate, formatModel, formatMs, formatPercent, formatTarget, jobHref } from "@/lib/format";
import { translate, type Locale, type TranslationKey } from "@/lib/i18n";
import { useLocale } from "@/app/LocaleProvider";
import { Interval, IntervalAxis, JobStatus, Meter, Outcome, PageHeader, Pager } from "@/app/ui";
import { NotSent, SettingsFields, SettingText, useSettingLabel } from "@/app/Settings";
import { Reported } from "@/app/TargetCheck";
import { RuleEditor } from "@/app/jobs/detail/RuleEditor";
import { SaveAsTestSet } from "@/app/jobs/detail/SaveAsTestSet";
import type { SettingValues, TraceRecord } from "@/lib/types";

type ActionKey = "duplicating" | "retrying" | "running" | "stopping" | "canceling" | "";

const ACTION_KEYS: Record<Exclude<ActionKey, "">, TranslationKey> = {
  duplicating: "detail.action.duplicating",
  retrying: "detail.action.retrying",
  running: "detail.action.running",
  stopping: "detail.action.stopping",
  canceling: "detail.action.canceling"
};

function asNumber(value: number | undefined, locale: Locale, digits = 3): string {
  return typeof value === "number" && Number.isFinite(value) ? value.toFixed(digits) : translate(locale, "common.notMeasured");
}

function Bars({ rows, neutral = false }: { rows: { label: string; rate: number; detail: string }[]; neutral?: boolean }) {
  return <div className="bars">{rows.map(row => <div className="bar-row" key={row.label}>
    <span>{row.label}</span>
    <Meter rate={row.rate} tone={neutral ? "neutral" : "auto"} />
    <span className="bar-value">{row.detail}</span>
  </div>)}</div>;
}

function Kpi({ label, value, sub }: { label: string; value: string | number; sub?: string }) {
  return <div className="kpi"><div className="kpi-label">{label}</div><div className="kpi-value">{value}</div>{sub && <div className="kpi-sub">{sub}</div>}</div>;
}

function asDuration(start: string | null, end: string | null, locale: Locale): string {
  if (!start || !end) return translate(locale, "common.na");
  const seconds = Math.floor((new Date(end).getTime() - new Date(start).getTime()) / 1000);
  if (!Number.isFinite(seconds) || seconds < 0) return translate(locale, "common.na");
  return locale === "ru"
    ? `${Math.floor(seconds / 60)}м ${seconds % 60}с`
    : `${Math.floor(seconds / 60)}m ${seconds % 60}s`;
}

function PanelError({ label, error }: { label: string; error: string }) {
  const { t } = useLocale();
  return error ? <p className="error" role="alert">{t("detail.panelError", { label, error })}</p> : null;
}

function Evidence({ trace, jobId, opened, children }: { trace: TraceRecord; jobId: string; opened: boolean; children?: ReactNode }) {
  const { locale, t } = useLocale();
  const [open, setOpen] = useState(opened);
  // The stored replies are large, so one is loaded when its attempt is opened.
  const replies = useRemoteResource(open ? trace.trace_id : null, () => getJobTraces(jobId, { limit: 100, onlyFailed: false, testCaseId: trace.test_case_id, withReply: true }));
  const reply = replies.data?.items.find(item => item.trace_id === trace.trace_id)?.target_result;
  return (
    <details className="evidence" open={open} onToggle={event => setOpen(event.currentTarget.open)}>
      <summary>
        <strong>{trace.test_case_id}</strong><span className="meta">{t("detail.evidence.attempt", { index: trace.attempt_index })}</span>
        <Outcome passed={trace.is_correct} />
        <span className="meta">{trace.oracle_type || t("detail.evidence.oracleUnavailable")} · {t("detail.score", { score: asNumber(trace.score, locale) })}</span>
      </summary>
      <p className="meta">{t("detail.evidence.trace")} <code>{trace.trace_id}</code> | {t("detail.evidence.run")} <code>{trace.run_id}</code><br />
        {t("detail.evidence.category")} {trace.category ?? t("common.na")} | {t("detail.evidence.source")} {trace.test_source ?? t("common.na")} | {formatDate(trace.created_at, locale)}</p>
      <div className="form-grid">
        <div><strong>{t("detail.expectedAnswer")}</strong><pre>{trace.expected_answer ?? t("detail.evidence.expectedUnavailable")}</pre></div>
        <div><strong>{t("detail.evidence.actualRaw")}</strong><pre>{trace.raw_output ?? t("detail.noOutputRecorded")}</pre></div>
      </div>
      {reply && <Reported reply={reply} />}
      <strong>{t("detail.evidence.normalizedOutput")}</strong><pre>{trace.normalized_output ?? t("common.notRecorded")}</pre>
      <strong>{t("detail.evidence.prompt")}</strong><pre>{trace.prompt ?? t("common.notRecorded")}</pre>
      <p><strong>{t("detail.evidence.oracle")}</strong> {trace.oracle_type ?? t("common.notRecorded")} | <strong>{t("detail.evidence.scoreLabel")}</strong> {asNumber(trace.score, locale)}</p>
      <p><strong>{t("detail.evidence.error")}</strong> {trace.error_type ?? t("detail.evidence.noneRecorded")}</p>
      <p><strong>{t("detail.explanation")}</strong> {trace.explanation ?? t("common.notRecorded")}</p>
      <div className="form-grid">
        <div><strong>{t("detail.evidence.oracleConfig")}</strong><pre>{trace.oracle_config == null ? t("common.notRecorded") : JSON.stringify(trace.oracle_config, null, 2)}</pre></div>
        <div><strong>{t("detail.evidence.oracleDetails")}</strong><pre>{trace.oracle_details == null ? t("common.notRecorded") : JSON.stringify(trace.oracle_details, null, 2)}</pre></div>
      </div>
      {children}
    </details>
  );
}

export default function JobDetailPage() {
  return <Suspense fallback={null}><JobDetailRoute /></Suspense>;
}

function JobDetailRoute() {
  const params = useSearchParams();
  const jobId = params.get("id") ?? "";
  // A route change owns fresh action locks, filters, and async lifetimes.
  return jobId ? <JobDetail key={jobId} jobId={jobId} openCase={params.get("case") ?? ""} /> : null;
}

function JobDetail({ jobId, openCase }: { jobId: string; openCase: string }) {
  const { locale, t } = useLocale();
  const router = useRouter();
  const [refresh, setRefresh] = useState(0);
  const [failedOffset, setFailedOffset] = useState(0);
  const settingLabel = useSettingLabel();
  const [altSettings, setAltSettings] = useState<SettingValues>({});
  const [altProvider, setAltProvider] = useState<string>();
  const [altModel, setAltModel] = useState<string>();
  const [altVersion, setAltVersion] = useState("");
  const [altTarget, setAltTarget] = useState("");
  const [failedFilter, setFailedFilter] = useState<{ kind: "errorType" | "category"; value: string } | null>(null);
  const [tracesOffset, setTracesOffset] = useState(0);
  const [traceCaseInput, setTraceCaseInput] = useState(openCase);
  const [traceCaseFilter, setTraceCaseFilter] = useState(openCase);
  const [onlyFailedTraces, setOnlyFailedTraces] = useState(!openCase);
  const [action, setAction] = useState<ActionKey>("");
  const [actionError, setActionError] = useState("");
  const [exportError, setExportError] = useState("");
  const [exporting, setExporting] = useState(false);
  const [copied, setCopied] = useState(false);
  const actionLock = useRef(false);
  const exportLock = useRef(false);
  const mounted = useRef(true);
  const [poll, setPoll] = useState(false);
  const pageSize = 20;

  const jobResource = useRemoteResource(jobId, () => getJob(jobId), refresh, action || poll ? 3000 : 0);
  const job = jobResource.data;
  const optionsResource = useRemoteResource("job-options", getJobOptions, refresh);
  const targets = optionsResource.data?.targets ?? [];
  const ownTarget = targets.find(target => target.id === job?.target_id);
  const altTargetId = targets.some(target => target.id === altTarget) ? altTarget
    : (ownTarget ?? targets[0])?.id ?? "";  // the change is often inside the system itself
  const providers = optionsResource.data?.providers ?? [];
  const againProvider = altProvider ?? (job && providers.includes(job.provider) ? job.provider : "ollama");
  const againModel = altModel ?? (againProvider === job?.provider ? job.model_name : "");
  const accepted = targets.length ? targets.find(target => target.id === altTargetId)?.settings : optionsResource.data?.settings_by_provider?.[againProvider];
  const keepsSettings = targets.length ? altTargetId === job?.target_id : true;
  const againSettings = Object.fromEntries(Object.entries(accepted ?? {}).map(([name, value]) =>
    [name, altSettings[name] ?? (keepsSettings ? job?.settings?.[name] : undefined) ?? value]));
  const againFields = <SettingsFields values={againSettings} onChange={(name, value) => setAltSettings(edits => ({ ...edits, [name]: value }))} />;
  // Evidence is reviewed once the run ends; a run that failed before its first attempt has none (attempts is null).
  const reviewKey = job?.linked_run_id && job.attempts !== null && !["queued", "running"].includes(job.status) ? `${jobId}:${job.linked_run_id}` : null;
  const reviewPoll = action || poll ? 3000 : 0;
  const reviewRevision = `${reviewKey}:${job?.status}`;
  const summaryResource = useRemoteResource(reviewKey ? `${reviewRevision}:summary` : null, () => getJobSummary(jobId), refresh, reviewPoll);
  const failedResource = useRemoteResource(reviewKey ? `${reviewRevision}:failed:${failedOffset}:${failedFilter?.kind}:${failedFilter?.value}` : null,
    () => getJobFailedCases(jobId, { limit: pageSize, offset: failedOffset, [failedFilter?.kind ?? "errorType"]: failedFilter?.value }), refresh, reviewPoll);
  const tracesResource = useRemoteResource(reviewKey ? JSON.stringify([reviewRevision, tracesOffset, onlyFailedTraces, traceCaseFilter]) : null,
    () => getJobTraces(jobId, { limit: pageSize, offset: tracesOffset, onlyFailed: onlyFailedTraces, testCaseId: traceCaseFilter }), refresh, reviewPoll);
  // Keep `:report` suffix for existing unit tests while refetching whenever locale changes.
  const reportResource = useRemoteResource(reviewKey ? `${reviewRevision}:${locale}:report` : null, () => getJobReport(jobId), refresh, reviewPoll);
  const summary = summaryResource.data;
  const failedCases = failedResource.data?.items || [];
  const failedTotal = failedResource.data?.total || 0;
  const traces = tracesResource.data?.items || [];
  const tracesTotal = tracesResource.data?.total || 0;
  const report = reportResource.data;
  const passRange = summary && formatConfidenceInterval(summary.report.pass_rate_ci_low, summary.report.pass_rate_ci_high, 1, locale);
  const canRun = !!job && ["draft", "queued"].includes(job.status) && !job.linked_run_id;
  const canRetry = !!job && ["failed", "canceled", "completed"].includes(job.status);
  const canStop = job?.status === "running" && !!job.progress_total && !job.stop_requested;
  const busy = !!action || !job || !!jobResource.error || jobResource.loading;

  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);
  const caseLoaded = !!openCase && !!traces.length;
  useEffect(() => { if (caseLoaded) document.getElementById("oracle-traces")?.scrollIntoView(); }, [caseLoaded]);
  useEffect(() => { setPoll(!!job && ["queued", "running"].includes(job.status)); }, [job?.status]);

  function refreshAll() { setRefresh(value => value + 1); }

  async function performAction(actionKey: Exclude<ActionKey, "">, execute: () => Promise<unknown>, navigate = false) {
    if (actionLock.current || busy) return;
    actionLock.current = true;
    setAction(actionKey);
    setActionError("");
    let navigating = false;
    try {
      const result = await execute();
      if (mounted.current && navigate) {
        router.push(jobHref((result as { job_id: string }).job_id));
        navigating = true;
      }
    } catch (error) {
      if (mounted.current) setActionError(error instanceof Error ? error.message : t("detail.actionFailed", { action: t(ACTION_KEYS[actionKey]) }));
    } finally {
      // Even a rejected POST can have changed persisted state.
      if (mounted.current) { refreshAll(); if (!navigating) setAction(""); }
      if (!navigating) actionLock.current = false;
    }
  }

  function handleCancel() {
    if (actionLock.current || busy || !(canRun || canStop)) return;
    const reason = canStop ? window.prompt(t("detail.promptStopReason"), t("detail.promptStopDefault"))
      : window.prompt(t("detail.promptCancelReason"), t("detail.promptCancelDefault"));
    if (reason === null) return;
    void performAction(canStop ? "stopping" : "canceling", () => cancelJob(jobId, reason));
  }

  async function exportFile(execute: () => Promise<void>) {
    if (exportLock.current) return;
    exportLock.current = true;
    setExporting(true);
    setExportError("");
    setCopied(false);
    try { await execute(); }
    catch (error) {
      if (mounted.current) {
        setExportError(t("detail.exportFailed", { error: error instanceof Error ? error.message : t("detail.exportFailedDefault") }));
      }
    } finally {
      exportLock.current = false;
      if (mounted.current) setExporting(false);
    }
  }

  const ruleEditor = (caseId: string) => job && <RuleEditor job={job} caseId={caseId} oracleTypes={optionsResource.data?.oracle_types ?? []} />;
  const emptyEvidence = job?.status === "draft" ? t("detail.empty.draft")
    : job?.status === "queued" ? t("detail.empty.queued")
    : job?.status === "running" || action === "running" ? t("detail.empty.running")
    : job?.status === "failed" ? t("detail.empty.failed")
    : job?.status === "canceled" ? t("detail.empty.canceled")
    : t("detail.empty.default");

  return (
    <main className="page">
      <PageHeader title={job ? formatModel(job) : t("detail.fallbackTitle")} subtitle={job && (job.dataset_version || job.input_path)}
        back={<Link className="back-link" href="/jobs">{t("detail.backToJobs")}</Link>} badge={job && <JobStatus status={job.status} />}>
          <button className="btn btn-secondary" onClick={refreshAll} type="button">{t("common.refresh")}</button>
          <button className="btn btn-secondary" disabled={busy || job?.status === "running"} onClick={() => void performAction("duplicating", () => duplicateJob(jobId), true)} type="button">{t("detail.duplicateJob")}</button>
          {canRetry && <button className="btn btn-secondary" disabled={busy} onClick={() => void performAction("retrying", () => retryJob(jobId, true), true)} type="button">{t("detail.retryQueue")}</button>}
          {canRun && <button className="btn btn-primary" disabled={busy} onClick={() => void performAction("running", () => runJob(jobId))} type="button">{job?.status === "queued" ? t("detail.runQueued") : t("detail.runEvaluation")}</button>}
          {canRun && <button className="btn btn-secondary" disabled={busy} onClick={handleCancel} type="button">{t("detail.cancelJob")}</button>}
          {canStop && <button className="btn btn-danger" disabled={busy} onClick={handleCancel} type="button">{t("detail.stopRun")}</button>}
          {job?.status === "completed" && job.source_job_id && <Link className="btn btn-primary" href={`/compare?baseline=${job.source_job_id}&candidate=${jobId}`}>{t("detail.compareWithSource")}</Link>}
          {job?.status === "completed" && <Link className={job.source_job_id ? "btn btn-secondary" : "btn btn-primary"} href={`/compare?baseline=${jobId}`}>{t("detail.compare")}</Link>}
      </PageHeader>
      {action && <p className="meta" role="status">{t("detail.actionStatus", { action: t(ACTION_KEYS[action]) })}</p>}
      {jobResource.loading && <p className="meta" role="status">{job ? t("detail.refreshingStatus") : t("detail.loadingDetail")}</p>}
      <PanelError label={t("detail.panelLabel.job")} error={jobResource.error} />
      {actionError && <p className="error" role="alert">{actionError}</p>}
      {job && (job.status === "running" || job.failure_reason) && <section className="panel grid">
          {job.status === "running" && !!job.progress_total && <div>
            <p className="meta progress-label">
              {job.stop_requested ? t("detail.stoppingAfterCurrent") : ""}
              {t("detail.progressOf", {
                done: job.progress_done ?? 0,
                total: job.progress_total,
                pct: formatPercent((job.progress_done ?? 0) / job.progress_total, 0, locale)
              })}
            </p>
            <Meter tone="brand" rate={(job.progress_done ?? 0) / job.progress_total}
              progress={{ label: t("detail.runProgress"), now: job.progress_done ?? 0, max: job.progress_total }} />
          </div>}
          {job.failure_reason && <p className="error" role="alert">{t("detail.failureReason")} {job.failure_reason}</p>}
      </section>}
      {job && <div className="job-layout">
        <section className="panel">
          <h2>{t("detail.summaryMetrics")}</h2>
          <PanelError label={t("detail.panelLabel.summary")} error={summaryResource.error} />
          {summary ? <>
            <div className="result">
              <Kpi label={t("detail.kpi.passRate")} value={`${asNumber(summary.report.accuracy * 100, locale, 1)}%`} sub={t("detail.kpi.ofAttempts", { passed: summary.report.passed, total: summary.report.total_test_cases })} />
              <div>
                <div className="intervals">
                  <Interval value={summary.report.accuracy} low={summary.report.pass_rate_ci_low} high={summary.report.pass_rate_ci_high} />
                  <IntervalAxis />
                </div>
                {passRange && <p className="meta">{t("detail.kpi.interval", { range: passRange })}</p>}
              </div>
            </div>
            <div className="kpi-grid">
              <Kpi label={summary.report.repeat_k ? `pass^${summary.report.repeat_k}` : "pass^k"}
                value={summary.report.pass_hat_k == null ? t("common.naUpper") : formatPercent(summary.report.pass_hat_k, 1, locale)}
                sub={summary.report.pass_hat_k == null ? t("detail.kpi.needsRepeats") : t("detail.kpi.passHatSub")} />
              <Kpi label={summary.report.repeat_k ? `pass@${summary.report.repeat_k}` : "pass@k"}
                value={summary.report.pass_at_k == null ? t("common.naUpper") : formatPercent(summary.report.pass_at_k, 1, locale)}
                sub={summary.report.pass_at_k == null ? t("detail.kpi.needsRepeats") : t("detail.kpi.passAtSub")} />
              {summary.report.schema_pass_rate != null && <Kpi label={t("detail.kpi.schemaPassRate")} value={formatPercent(summary.report.schema_pass_rate, 1, locale)} sub={t("detail.kpi.schemaAttempts", { count: summary.report.schema_attempt_count ?? 0 })} />}
              <Kpi label={t("detail.kpi.uniqueCases")} value={summary.report.unique_test_cases ?? t("common.notReported")} sub={t("detail.kpi.attemptsCount", { count: summary.report.total_test_cases })} />
              <Kpi label={t("detail.kpi.latencyP50")} value={formatMs(summary.report.p50_latency_ms, locale)}
                sub={job.provider === "mock"
                  ? t("detail.kpi.latencySubMock", { p95: formatMs(summary.report.p95_latency_ms, locale) })
                  : t("detail.kpi.latencySubReal", { p95: formatMs(summary.report.p95_latency_ms, locale), mean: formatMs(summary.report.average_latency_ms, locale) })} />
            </div>
            <div className="split">
            {!!summary.report.category_reports?.length && <div>
              <h3 className="section-title">{t("detail.passRateByCategory")}</h3>
              <Bars rows={[...summary.report.category_reports].sort((a, b) => a.accuracy - b.accuracy).map(item => ({
                label: item.category, rate: item.accuracy, detail: `${formatPercent(item.accuracy, 0, locale)} · ${item.passed}/${item.total_test_cases}`
              }))} />
            </div>}
            <div>
            {!!Object.keys(summary.report.error_distribution ?? {}).length && <div>
              <h3 className="section-title">{t("detail.failureTypes")}</h3>
              <Bars neutral rows={Object.entries(summary.report.error_distribution ?? {}).sort((a, b) => b[1] - a[1]).map(([type, count]) => ({
                label: type, rate: summary.report.failed ? count / summary.report.failed : 0,
                detail: count === 1 ? t("detail.attemptSingular", { count }) : t("detail.attemptPlural", { count })
              }))} />
            </div>}
            {!!summary.report.flaky_cases?.length && <div>
              <h3 className="section-title">{t("detail.flakyCases", { count: summary.report.flaky_cases.length })}</h3>
              <p className="meta">{t("detail.flakyHint")}{summary.report.flaky_cases.length > 10 && ` ${t("detail.flakyMore", { count: summary.report.flaky_cases.length })}`}</p>
              <Bars neutral rows={summary.report.flaky_cases.slice(0, 10).map(item => ({
                label: item.test_case_id, rate: item.flip_rate, detail: `${formatPercent(item.flip_rate, 0, locale)} · ${item.passed}/${item.attempts}`
              }))} />
            </div>}
            </div>
            </div>
            <details className="notes">
              <summary>{t("detail.howComputed")}</summary>
              <p className="meta">{t("detail.howComputedBody")}</p>
              <p className="meta">{t("detail.latencySources", {
                sources: Object.entries(summary.report.latency_sources ?? {}).map(([source, count]) => `${source}: ${count}`).join(", ") || t("detail.latencySourcesEmpty")
              })}</p>
              {!!summary.report.measurement_notes?.length && <ul className="meta">{summary.report.measurement_notes.map((note, index) => <li key={index}>{note}</li>)}</ul>}
            </details>
            {job.status !== "completed" && <p className="meta">{t("detail.partialEval")}</p>}
          </> : !summaryResource.error && <p className="meta">{summaryResource.loading ? t("detail.loadingSummary") : emptyEvidence}</p>}
        </section>

        <aside className="panel facts job-facts">
          <h2>{t("detail.overview")}</h2>
            <div><strong>{t("detail.providerModel")}</strong><div className="meta">{job.provider} / <code>{formatModel(job)}</code>{job.target_id && <> · {t("detail.target")} <code>{job.target_id}</code></>}</div></div>
            <div><strong>{t("detail.datasetMode")}</strong><div className="meta"><code>{job.input_path}</code><br />{job.dataset_version || t("common.datasetDefined")} / {job.evaluation_mode}</div></div>
            <div><strong>{t("detail.runSettings")}</strong><div className="meta">{t("detail.runSettingsValue", {
              repeat: job.repeat_count,
              temp: job.temperature,
              tokens: job.max_output_tokens,
              limit: job.limit ? t("detail.runSettingsLimit", { limit: job.limit }) : ""
            })}</div><NotSent target={ownTarget} /></div>
            {Object.entries(job.settings ?? {}).filter(([, value]) => value !== "").map(([name, value]) =>
              <div key={name}><strong>{settingLabel(name)}</strong><div><SettingText value={value} /></div></div>)}
            <div><strong>{t("detail.timing")}</strong><div className="meta">
              {t("detail.submittedAt", { date: formatDate(job.created_at, locale) })}
              {job.completed_at && t("detail.finishedAt", {
                date: formatDate(job.completed_at, locale),
                duration: asDuration(job.started_at, job.completed_at, locale)
              })}
            </div></div>
          {job.regraded_from && <p className="meta">{t("rule.regradedFrom")} <Link href={jobHref(job.regraded_from)}>{job.regraded_from.slice(0, 8)}</Link></p>}
          {job.fingerprint && <p className="meta">{t("detail.server", { details: [
            [job.fingerprint.server_kind, job.fingerprint.server_version].filter(Boolean).join(" "),
            job.fingerprint.quantization,
            job.fingerprint.digest && t("detail.serverDigest", { digest: job.fingerprint.digest.slice(0, 12) }),
            job.fingerprint.response_model ?? job.fingerprint.model_as_sent,
            job.fingerprint.weak && t("detail.serverWeak")
          ].filter(Boolean).join(" · ") })}</p>}
          {job.source_job_id && <p className="meta">{t("detail.sourceJob")} <Link href={jobHref(job.source_job_id)}><u>{job.source_job_id.slice(0, 8)}</u></Link></p>}
          {job.notes && <p className="meta">{t("detail.notes")} {job.notes}</p>}
          <details className="notes">
            <summary>{t("detail.identifiers")}</summary>
            <p className="meta">{t("detail.jobId")} <code>{jobId}</code></p>
            {job.linked_run_id && <p className="meta">{t("detail.evidence.run")} <code>{job.linked_run_id}</code></p>}
            {job.dataset_sha256 && <p className="meta">{t("detail.datasetSha")} <code>{job.dataset_sha256}</code></p>}
            {job.started_at && <p className="meta">{t("detail.startedAt", { date: formatDate(job.started_at, locale) })}</p>}
            <p className="meta">{t("detail.oracleLabelNote")} <code>{job.oracle_profile}</code> {t("detail.oracleLabelNoteEnd")}</p>
          </details>
          <PanelError label={t("detail.panelLabel.targets")} error={optionsResource.error} />
          <details className="notes">
            <summary>{t("detail.againSummary")}</summary>
            {targets.length ? <div className="form-grid">
              <label>{t("detail.altTarget")}
                <select value={altTargetId} onChange={event => { setAltTarget(event.target.value); setAltSettings({}); }}>
                  {targets.map(target => <option key={target.id} value={target.id}>{formatTarget(target)}</option>)}
                </select>
              </label>
              <label>{t("newJob.modelVersion")}
                <input className="input" value={altVersion} placeholder="0.01"
                  onChange={event => setAltVersion(event.target.value)} />
              </label>
              {againFields}
              <button className="btn btn-secondary" type="button" disabled={busy || !altTargetId}
                onClick={() => void performAction("duplicating", () => duplicateJob(jobId, { target_id: altTargetId, model_version: altVersion.trim(), settings: againSettings }), true)}>
                {t("detail.createComparableDraft")}
              </button>
            </div> : <div className="form-grid">
              <label>{t("detail.altProvider")}
                <select value={againProvider} onChange={event => { setAltProvider(event.target.value); setAltSettings({}); }}>
                  {providers.map(provider => <option key={provider} value={provider}>{provider}</option>)}
                </select>
              </label>
              <label>{t("detail.altModel")}
                <input className="input" value={againModel} placeholder={againProvider === "mock" ? t("detail.altModelPlaceholderMock") : t("detail.altModelPlaceholderOther")}
                  onChange={event => setAltModel(event.target.value)} />
              </label>
              <label>{t("newJob.modelVersion")}
                <input className="input" value={altVersion} placeholder="0.01" onChange={event => setAltVersion(event.target.value)} />
              </label>
              {againFields}
              <button className="btn btn-secondary" type="button" disabled={busy || !againModel.trim()}
                onClick={() => void performAction("duplicating", () => duplicateJob(jobId, { provider: againProvider, model_name: againModel.trim(), model_version: altVersion.trim(), settings: againSettings }), true)}>
                {t("detail.createComparableDraft")}
              </button>
            </div>}
            <p className="meta">{t("detail.againHint")}</p>
          </details>
        </aside>

        {reviewKey && <>
        <section className="panel">
          <h2>{t("detail.failedAttempts", { count: failedTotal })}</h2>
          <PanelError label={t("detail.panelLabel.failedAttempts")} error={failedResource.error} />
          {summary && (() => {
            const options = [
              ...Object.entries(summary.report.error_distribution ?? {}).map(([value, count]) => ({ kind: "errorType" as const, value, count })),
              ...(summary.report.category_reports ?? []).filter(item => item.failed > 0)
                .map(item => ({ kind: "category" as const, value: item.category, count: item.failed }))
            ];
            const pick = (next: typeof failedFilter) => { setFailedFilter(next); setFailedOffset(0); };
            return options.length > 1 && <div className="chips" role="group" aria-label={t("detail.filterFailedAttempts")}>
              <button className="chip" type="button" aria-pressed={!failedFilter} onClick={() => pick(null)}>{t("common.all")}<span className="chip-count">{summary.report.failed}</span></button>
              {options.map(option => {
                const active = failedFilter?.kind === option.kind && failedFilter.value === option.value;
                return <button key={`${option.kind}:${option.value}`} className="chip" type="button" aria-pressed={active}
                  onClick={() => pick(active ? null : { kind: option.kind, value: option.value })}>
                  {option.kind === "category" ? t("detail.categoryChip", { category: option.value }) : option.value}<span className="chip-count">{option.count}</span>
                </button>;
              })}
            </div>;
          })()}
          {!failedCases.length ? !failedResource.error && <p className="meta">{failedResource.loading ? t("detail.loadingFailedAttempts") : job.status === "completed" && failedResource.data ? t("detail.noFailedOnPage") : emptyEvidence}</p> :
            <div className="evidence-list">{failedCases.map(item => <details className="evidence" key={`${item.test_case_id}:${item.attempt_index}`}>
              <summary><strong>{item.test_case_id}</strong><span className="meta">{t("detail.attemptMeta", { index: item.attempt_index, category: item.category ?? t("detail.uncategorized") })}</span>
                <Outcome passed={false} label={item.error_type ?? t("detail.incorrectAnswer")} /><span className="meta">{t("detail.score", { score: asNumber(item.score, locale) })}</span></summary>
              <p className="meta">{t("detail.failedItemMeta", {
                category: item.category ?? t("common.na"),
                source: item.test_source ?? t("common.na"),
                oracle: item.oracle_type ?? t("common.na"),
                latency: asNumber(item.latency_ms, locale, 2)
              })}</p>
              <div className="form-grid">
                <div><strong>{t("detail.expectedAnswer")}</strong><pre>{item.expected_answer ?? t("common.notRecorded")}</pre></div>
                <div><strong>{t("detail.actualAnswer")}</strong><pre>{item.actual_answer ?? t("detail.noOutputRecorded")}</pre></div>
              </div>
              <p><strong>{t("detail.explanation")}</strong> {item.explanation ?? t("common.notRecorded")}</p>
              <a className="btn btn-secondary" href="#oracle-traces" onClick={() => {
                setTraceCaseInput(item.test_case_id); setTraceCaseFilter(item.test_case_id); setTracesOffset(0); setOnlyFailedTraces(false);
              }}>{t("detail.viewCaseTraces", { index: item.attempt_index })}</a>
              {ruleEditor(item.test_case_id)}
            </details>)}</div>}
          <Pager offset={failedOffset} count={failedCases.length} total={failedTotal} pageSize={pageSize} loading={failedResource.loading} onPage={setFailedOffset} />
        </section>

        <section className="panel" id="oracle-traces">
          <h2>{t("detail.oracleTraces", { count: tracesTotal })}</h2>
          <div className="btn-row">
            <label>{t("detail.filterCase")}<input className="input" placeholder="test_case_id" value={traceCaseInput} onChange={event => setTraceCaseInput(event.target.value)} onKeyDown={event => { if (event.key === "Enter") { setTraceCaseFilter(traceCaseInput.trim()); setTracesOffset(0); } }} /></label>
            <label className="checkbox-label"><input type="checkbox" checked={onlyFailedTraces} onChange={event => { setOnlyFailedTraces(event.target.checked); setTracesOffset(0); }} />{t("detail.failedOnly")}</label>
            <button className="btn btn-secondary" onClick={() => { setTraceCaseFilter(traceCaseInput.trim()); setTracesOffset(0); }} type="button">{t("detail.applyFilter")}</button>
            <button className="btn btn-secondary" onClick={() => { setTraceCaseInput(""); setTraceCaseFilter(""); setTracesOffset(0); }} type="button">{t("detail.clearFilter")}</button>
          </div>
          <PanelError label={t("detail.panelLabel.traces")} error={tracesResource.error} />
          {traceCaseFilter && <p className="meta">{t("detail.activeCaseBefore")} <code>{traceCaseFilter}</code>{t("detail.activeCaseAfter")}</p>}
          {!traces.length ? !tracesResource.error && <p className="meta">{tracesResource.loading ? t("detail.loadingTraces") : tracesResource.data && job.status === "completed" ? t("detail.noTracesMatch") : emptyEvidence}</p> :
            <div className="evidence-list">{traces.map(trace => <Evidence key={trace.trace_id} trace={trace} jobId={jobId} opened={!!openCase && trace.test_case_id === openCase}>{ruleEditor(trace.test_case_id)}</Evidence>)}</div>}
          <Pager offset={tracesOffset} count={traces.length} total={tracesTotal} pageSize={pageSize} loading={tracesResource.loading} onPage={setTracesOffset} />
        </section>

        <section className="panel">
          <h2>{t("detail.reportsAndExports")}</h2>
          <PanelError label={t("detail.panelLabel.markdownReport")} error={reportResource.error} />
          {exportError && <p className="error" role="alert">{exportError}</p>}
          {copied && <p className="success" role="status">{t("detail.markdownCopied")}</p>}
          <div className="btn-row">
            <button className="btn btn-primary" disabled={exporting || !report?.markdown_report} onClick={() => void exportFile(async () => {
              if (!report) return;
              await navigator.clipboard.writeText(report.markdown_report);
              if (mounted.current) setCopied(true);
            })} type="button">{t("detail.copyMarkdown")}</button>
            <button className="btn btn-secondary" disabled={exporting || !report?.markdown_report} onClick={() => void exportFile(async () => {
              if (report) saveDownload(new Blob([report.markdown_report], { type: "text/markdown;charset=utf-8" }), `evaluation-report-${jobId}.md`);
            })} type="button">{t("detail.downloadMd")}</button>
            <button className="btn btn-secondary" disabled={exporting || !reviewKey} onClick={() => void exportFile(async () => {
              const payload = await getJobClientReport(jobId, 25);
              if (mounted.current) saveDownload(new Blob([JSON.stringify(payload, null, 2)], { type: "application/json;charset=utf-8" }), `evaluation-client-report-${jobId}.json`);
            })} type="button">{t("detail.downloadClientJson")}</button>
            <button className="btn btn-secondary" disabled={exporting || !reviewKey} onClick={() => void exportFile(async () => {
              const blob = await getJobFailedCasesCsv(jobId);
              if (mounted.current) saveDownload(blob, `evaluation-failed-cases-${jobId}.csv`);
            })} type="button">{t("detail.downloadFailedCsv")}</button>
            <button className="btn btn-secondary" disabled={exporting || !job.dataset_snapshot?.length} onClick={() => saveJsonLines(job.dataset_snapshot ?? [], `test-cases-${jobId}.jsonl`)} type="button">{t("rule.downloadCases")}</button>
          </div>
          <p className="meta">{t("detail.exportNote")}</p>
          {!!job.dataset_snapshot?.length && <SaveAsTestSet job={job} />}
          {exporting && <p className="meta" role="status">{t("detail.preparingExport")}</p>}
          {report?.markdown_report ? <details className="notes"><summary>{t("detail.previewMarkdown")}</summary><pre>{report.markdown_report}</pre></details> : !reportResource.error && <p className="meta">{reportResource.loading ? t("detail.loadingReport") : emptyEvidence}</p>}
        </section>
        </>}
      </div>}
    </main>
  );
}
