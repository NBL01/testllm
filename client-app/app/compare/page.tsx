"use client";

import { Fragment, Suspense, useState, type ReactNode } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { compareRuns, getJob, listJobs, regradeJob } from "@/lib/api";
import { ApiClientError } from "@/lib/apiClient";
import { formatConfidenceInterval, formatDate, formatModel, formatMs, formatPercent, formatPValue, jobHref } from "@/lib/format";
import { translateCompareIssue, type Locale, type TranslationKey } from "@/lib/i18n";
import { useRemoteResource } from "@/lib/useRemoteResource";
import { useLocale } from "@/app/LocaleProvider";
import { Interval, IntervalAxis, PageHeader, VerdictBanner } from "@/app/ui";
import { SettingText, useSettingLabel } from "@/app/Settings";
import type { CaseChange, EvaluationJob, MetricsReport, RunComparison, StatisticalSignificance } from "@/lib/types";

type Outcome = { comparable: true; data: RunComparison } | { comparable: false; issues: string[] };

type MetricRow = {
  key: TranslationKey;
  value: (report: MetricsReport) => number | null | undefined;
  ci?: (report: MetricsReport, locale: Locale) => string | null;
  useSignificance?: boolean;
  kind: "rate" | "ms";
};

const METRICS: MetricRow[] = [
  {
    key: "compare.metric.passRate",
    value: report => report.accuracy,
    ci: (report, locale) => formatConfidenceInterval(report.pass_rate_ci_low, report.pass_rate_ci_high, 1, locale),
    useSignificance: true,
    kind: "rate"
  },
  { key: "compare.metric.passHatK", value: report => report.pass_hat_k, kind: "rate" },
  { key: "compare.metric.passAtK", value: report => report.pass_at_k, kind: "rate" },
  { key: "compare.metric.schemaPassRate", value: report => report.schema_pass_rate, kind: "rate" },
  { key: "compare.metric.latencyP50", value: report => report.p50_latency_ms, kind: "ms" },
  { key: "compare.metric.latencyP95", value: report => report.p95_latency_ms, kind: "ms" }
];

function signedPercent(rate: number, locale: Locale): string {
  return `${rate > 0 ? "+" : ""}${formatPercent(rate, 1, locale)}`;
}

const VERDICTS: Record<StatisticalSignificance["verdict"], { tone: "good" | "bad" | "warn" | "neutral"; key: TranslationKey; short: TranslationKey }> = {
  improved: { tone: "good", key: "compare.verdict.improved", short: "compare.improved" },
  regressed: { tone: "bad", key: "compare.verdict.regressed", short: "compare.regressed" },
  inconclusive: { tone: "warn", key: "compare.verdict.inconclusive", short: "compare.inconclusive" },
  within_noise: { tone: "neutral", key: "compare.verdict.withinNoise", short: "compare.withinNoise" }
};

function Answer({ result, baseline, candidate }: { result: RunComparison; baseline: EvaluationJob; candidate: EvaluationJob }) {
  const { locale, t } = useLocale();
  const test = result.statistical_significance;
  const paired = result.paired_difference;
  const verdict = test && VERDICTS[test.verdict];
  const failed = result.failed_calls;
  const failedDecide = !!failed && failed.verdict_counted !== failed.verdict_left_out;
  const points = (value: number) => `${value > 0 ? "+" : ""}${(value * 100).toFixed(0)} ${t("compare.pts")}`;
  // Symmetric axis around zero, rounded out to the next 5 points.
  const edge = paired ? Math.ceil(Math.max(Math.abs(paired.ci_low), Math.abs(paired.ci_high), paired.min_effect) * 20) / 20 : 0;
  const axis = { ticks: [-edge, 0, edge], min: -edge, max: edge };
  const runs = [
    { label: t("compare.baseline"), job: baseline, report: result.baseline_report, muted: true },
    { label: t("compare.candidate"), job: candidate, report: result.candidate_report, muted: false }
  ];
  return <>
    <VerdictBanner tone={verdict?.tone ?? "neutral"} title={t(failedDecide ? "compare.verdict.failedCalls" : verdict?.key ?? "compare.results")}>
      {paired && <p>
        {t(paired.bound_only ? "compare.pairedBound" : "compare.pairedDifference", {
          diff: signedPercent(paired.mean, locale),
          low: signedPercent(paired.ci_low, locale),
          high: paired.bound_only ? formatPercent(paired.ci_high, 1, locale) : signedPercent(paired.ci_high, locale)
        })}{" "}
        {test?.verdict === "within_noise" && t("compare.ruledOut", { effect: formatPercent(paired.min_effect, 0, locale) })}
        {test?.verdict === "inconclusive" && !failedDecide && paired.cases_needed > paired.cases && t("compare.casesNeeded", {
          cases: paired.cases, mde: formatPercent(paired.mde, 0, locale), needed: paired.cases_needed, effect: formatPercent(paired.min_effect, 0, locale) })}
      </p>}
      {failed && <p>{t("compare.failedCalls", { cases: failed.cases, baseline: failed.baseline, candidate: failed.candidate })}{" "}
        {failedDecide && t("compare.failedCallsDecide", { counted: t(VERDICTS[failed.verdict_counted].short), leftOut: t(VERDICTS[failed.verdict_left_out].short) })}</p>}
      {test && <p className="meta">{t("compare.significanceDetail", {
        pValue: formatPValue(test.p_value, locale),
        improved: test.improved_cases,
        regressed: test.regressed_cases,
        discordant: test.discordant_pairs,
        pairWord: test.discordant_pairs === 1 ? t("compare.pairSingular") : t("compare.pairPlural")
      })}</p>}
    </VerdictBanner>
    <div className={`split tone-${verdict?.tone ?? "neutral"}`}>
      <div>
        <h3 className="section-title">{t("compare.passRates")}</h3>
        <div className="intervals">
          {runs.map(run => <Fragment key={run.label}>
            <span>{run.label}<div className="meta">{formatModel(run.job)}</div></span>
            <Interval value={run.report.accuracy} low={run.report.pass_rate_ci_low} high={run.report.pass_rate_ci_high} muted={run.muted} />
            <strong className="num">{formatPercent(run.report.accuracy, 1, locale)}</strong>
          </Fragment>)}
          <IntervalAxis />
        </div>
      </div>
      {paired && <div>
        <h3 className="section-title">{t("compare.difference")}</h3>
        <div className="intervals">
          <span>{t("compare.differenceLabel")}</span>
          <Interval value={paired.mean} low={paired.ci_low} high={paired.ci_high} band={paired.min_effect} {...axis} />
          <strong className="num">{signedPercent(paired.mean, locale)}</strong>
          <IntervalAxis {...axis} format={points} />
        </div>
        <p className="meta">{t("compare.differenceBand", { effect: formatPercent(paired.min_effect, 0, locale) })}</p>
      </div>}
    </div>
  </>;
}

/** The lines and sentences of a long text that the other text does not have; two long prompts often start the same. */
function onlyHere(value: unknown, other: unknown) {
  if (typeof value !== "string" || typeof other !== "string" || Math.max(value.length, other.length) <= 60) return value;
  const parts = (text: string) => text.split(/\n+|(?<=[.!?]) +/), theirs = new Set(parts(other));
  return parts(value).filter(part => !theirs.has(part)).join("\n") || "—";
}

function Changed({ result: { differences, sources_changed: sources, answers_changed: answers } }: { result: RunComparison }) {
  const { t } = useLocale();
  const settingLabel = useSettingLabel();
  return <div>
    <h3 className="section-title">{t("compare.changed")}</h3>
    {differences.length ? <div className="table-wrap"><table>
      <thead><tr><th /><th>{t("compare.baseline")}</th><th>{t("compare.candidate")}</th></tr></thead>
      <tbody>{differences.map(({ name, baseline, candidate }) => {
        const cut = (value: unknown, other: unknown) => name === "digest" || name === "target_sha256" ? String(value).slice(0, 12) : onlyHere(value, other);
        return <tr key={name}>
          <td>{name.startsWith("settings.") ? settingLabel(name.slice("settings.".length)) : t(`compare.changed.${name}` as TranslationKey)}</td>
          <td><SettingText value={cut(baseline, candidate)} /></td><td><SettingText value={cut(candidate, baseline)} /></td>
        </tr>;
      })}</tbody>
    </table>
      {differences.some(({ baseline, candidate }) => onlyHere(baseline, candidate) !== baseline) && <p className="meta">{t("compare.changedPart")}</p>}
    </div> : !sources?.cases && <p className="meta">{t("compare.changedNothing")}</p>}
    {answers?.cases === 0 && <p>{t("compare.sameAnswers")}</p>}
    {!!sources?.cases && <p>{t("compare.changedSources", { cases: sources.cases, of: sources.of })}</p>}
  </div>;
}

function show(value: number | null | undefined, kind: MetricRow["kind"], locale: Locale, naUpper: string): string {
  if (value == null || !Number.isFinite(value)) return naUpper;
  return kind === "rate" ? formatPercent(value, 1, locale) : formatMs(value, locale);
}

/** A plain number unless the API gave this change a verdict. */
function Delta({ before, after, kind, verdict }: {
  before?: number | null; after?: number | null; kind: MetricRow["kind"]; verdict?: StatisticalSignificance["verdict"];
}) {
  const { t } = useLocale();
  if (before == null || after == null) return <span className="meta">—</span>;
  const diff = after - before;
  // Below the displayed precision a change is noise, not a regression.
  const precision = kind === "rate" ? 0.0005 : 0.5;
  if (Math.abs(diff) < precision) return <span className="meta">{t("compare.noChange")}</span>;
  const sign = diff > 0 ? "+" : "";
  const text = kind === "rate"
    ? `${sign}${(diff * 100).toFixed(1)} ${t("compare.pts")}`
    : `${sign}${diff.toFixed(0)} ${t("common.ms")}`;
  return <span className="delta">{text}{verdict && ` · ${t(VERDICTS[verdict].short)}`}</span>;
}

function Shift({ before, after }: { before?: number | null; after?: number | null }) {
  return before == null || after == null ? null : <Interval value={after} from={before} />;
}

async function loadComparison(baseline: EvaluationJob, candidate: EvaluationJob): Promise<Outcome> {
  try {
    return { comparable: true, data: await compareRuns(baseline.linked_run_id!, candidate.linked_run_id!) };
  } catch (error) {
    if (error instanceof ApiClientError && error.status === 409) {
      const detail = (error.responseBody as { detail?: { issues?: unknown } } | undefined)?.detail;
      return { comparable: false, issues: Array.isArray(detail?.issues) ? detail.issues.map(String) : [error.detail] };
    }
    throw error;
  }
}

function CaseList({ title, items, empty, runs }: { title: string; items: CaseChange[]; empty: string; runs: [EvaluationJob, EvaluationJob] }) {
  const { t } = useLocale();
  const answers = (job: EvaluationJob, item: CaseChange, passed: number, label: string) =>
    <Link href={`${jobHref(job.job_id)}&case=${encodeURIComponent(item.test_case_id)}`} title={t("compare.openAnswers", { run: label })}
      aria-label={`${passed}/${item.attempts}. ${t("compare.openAnswers", { run: label })}`}>{passed}/{item.attempts}</Link>;
  return (
    <div>
      <h3 className="section-title">{title} ({items.length})</h3>
      {items.length ? <ul className="case-list">{items.map(item => (
        <li key={item.test_case_id}>
          <strong>{item.test_case_id}</strong> <span className="meta">{item.category}</span>
          <span className="case-move">{answers(runs[0], item, item.baseline_passed, t("compare.baseline"))} → {answers(runs[1], item, item.candidate_passed, t("compare.candidate"))}</span>
        </li>
      ))}</ul> : <p className="meta">{empty}</p>}
    </div>
  );
}

function MatchRules({ baselineId, candidateId, onMatched }: { baselineId: string; candidateId: string; onMatched: (baseline: string, candidate: string) => void }) {
  const { t } = useLocale();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const match = async (jobId: string, rulesFrom: string, done: (id: string) => void) => {
    setBusy(true);
    setError("");
    try {
      const { job } = await regradeJob(jobId, { save: true, rules_from_job_id: rulesFrom });
      if (job) done(job.job_id);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : t("rule.failed"));
    } finally {
      setBusy(false);
    }
  };
  return <div>
    <p>{t("rule.matchHint")}</p>
    <div className="btn-row">
      <button className="btn btn-secondary" type="button" disabled={busy}
        onClick={() => void match(baselineId, candidateId, id => onMatched(id, candidateId))}>{t("rule.matchBaseline")}</button>
      <button className="btn btn-secondary" type="button" disabled={busy}
        onClick={() => void match(candidateId, baselineId, id => onMatched(baselineId, id))}>{t("rule.matchCandidate")}</button>
    </div>
    {error && <p className="error" role="alert">{error}</p>}
  </div>;
}

function CompareFallback() {
  const { t } = useLocale();
  return <main className="page"><p className="meta">{t("compare.loading")}</p></main>;
}

export default function ComparePage() {
  return <Suspense fallback={<CompareFallback />}><Compare /></Suspense>;
}

function Compare() {
  const { locale, t } = useLocale();
  const router = useRouter();
  const params = useSearchParams();
  const baselineId = params.get("baseline") ?? "";
  const candidateId = params.get("candidate") ?? "";

  const updateSelection = (nextBaseline: string, nextCandidate: string) => {
    const search = new URLSearchParams();
    if (nextBaseline) search.set("baseline", nextBaseline);
    if (nextCandidate) search.set("candidate", nextCandidate);
    const qs = search.toString();
    router.replace(`/compare${qs ? `?${qs}` : ""}`);
  };

  const jobsResource = useRemoteResource("completed-jobs", () => listJobs({ status: "completed", limit: 200 }));
  const loadedJobs = (jobsResource.data?.items ?? []).filter(job => job.linked_run_id);
  const loadedIds = new Set(loadedJobs.map(job => job.job_id));

  const missingIds = jobsResource.data
    ? [...new Set([baselineId, candidateId].filter(id => Boolean(id) && !loadedIds.has(id)))].sort()
    : [];
  const missingKey = missingIds.length ? missingIds.join(",") : null;
  const extraResource = useRemoteResource(missingKey, () =>
    Promise.all(missingIds.map(id => Promise.resolve().then(() => getJob(id)).catch(() => null)))
  );

  const extraJobs = (extraResource.data ?? []).filter(
    (job): job is EvaluationJob => Boolean(job && job.status === "completed" && job.linked_run_id)
  );

  const allJobs = [
    ...loadedJobs,
    ...extraJobs.filter(extra => !loadedIds.has(extra.job_id))
  ];

  const getJobError = (id: string) => {
    if (!id) return null;
    if (jobsResource.loading || extraResource.loading) return null;
    if (!allJobs.some(job => job.job_id === id)) {
      return t("compare.jobNotFound", { id });
    }
    return null;
  };

  const baselineError = getJobError(baselineId);
  const candidateError = getJobError(candidateId);

  const baseline = allJobs.find(job => job.job_id === baselineId);
  const candidate = allJobs.find(job => job.job_id === candidateId);
  const ready = !!baseline && !!candidate && baseline.job_id !== candidate.job_id;
  const comparison = useRemoteResource(ready ? `${baselineId}:${candidateId}` : null, () => loadComparison(baseline!, candidate!));
  const outcome = comparison.data;
  const result = outcome?.comparable ? outcome.data : null;
  const categories = result ? [...new Set([...(result.baseline_report.category_reports ?? []), ...(result.candidate_report.category_reports ?? [])].map(item => item.category))].sort() : [];
  const categoryRate = (report: MetricsReport, category: string) => report.category_reports?.find(item => item.category === category)?.accuracy;

  const jobLabel = (job: EvaluationJob) =>
    `${t("jobs.jobFallback", { id: job.job_id.slice(0, 8) })} · ${formatModel(job)} · ${formatDate(job.created_at, locale)}`;

  const baselineLabel = <span className="key key-ring">{t("compare.baseline")}</span>;
  const candidateLabel = <span className="key">{t("compare.candidate")}</span>;

  const picker = (label: ReactNode, value: string, onChange: (id: string) => void, errorMsg?: string | null) => (
    <label>
      {label}
      <select
        value={allJobs.some(job => job.job_id === value) ? value : ""}
        onChange={event => onChange(event.target.value)}
      >
        <option value="">{t("compare.selectCompletedJob")}</option>
        {allJobs.map(job => <option key={job.job_id} value={job.job_id}>{jobLabel(job)}</option>)}
      </select>
      {errorMsg && <p className="error" role="alert">{errorMsg}</p>}
    </label>
  );

  return (
    <main className="page">
      <PageHeader title={t("compare.title")} subtitle={t("compare.subtitle")} />

      <section className="panel grid">
        <div className="form-grid">
          {picker(baselineLabel, baselineId, id => updateSelection(id, candidateId), baselineError)}
          {picker(candidateLabel, candidateId, id => updateSelection(baselineId, id), candidateError)}
        </div>
        <div className="btn-row">
          <button className="btn btn-secondary" type="button" disabled={!baselineId && !candidateId}
            onClick={() => updateSelection(candidateId, baselineId)}>{t("compare.swap")}</button>
          {baseline && <Link className="btn btn-secondary" href={jobHref(baseline.job_id)}>{t("compare.openBaseline")}</Link>}
          {candidate && <Link className="btn btn-secondary" href={jobHref(candidate.job_id)}>{t("compare.openCandidate")}</Link>}
        </div>
        {jobsResource.error && <p className="error" role="alert">{t("compare.jobsError")} {jobsResource.error}</p>}
        {!jobsResource.loading && !allJobs.length && !jobsResource.error && <p className="meta">{t("compare.noCompletedJobs")}</p>}
        {baselineId && baselineId === candidateId && <p className="meta">{t("compare.chooseTwoDifferent")}</p>}
      </section>

      {ready && <section className="panel grid compare" aria-live="polite">
        {comparison.loading && !outcome && <p className="meta">{t("compare.comparing")}</p>}
        {comparison.error && <p className="error" role="alert">{t("compare.comparisonError")} {comparison.error}</p>}
        {outcome && !outcome.comparable && <div role="alert">
          <h2>{t("compare.notComparable")}</h2>
          <p>{t("compare.notComparableIntro")}</p>
          <ul>{outcome.issues.map(issue => <li key={issue}>{translateCompareIssue(issue, locale)} <code className="meta">{issue}</code></li>)}</ul>
          <MatchRules key={`${baselineId}:${candidateId}`} baselineId={baselineId} candidateId={candidateId} onMatched={updateSelection} />
        </div>}
        {result && <>
          <Answer result={result} baseline={baseline!} candidate={candidate!} />
          <Changed result={result} />
          <div>
          <h3 className="section-title">{t("compare.allMetrics")} <span className="meta">{t("compare.comparable")}</span></h3>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>{t("compare.col.metric")}</th>
                  <th>{baselineLabel}<div className="meta">{formatModel(baseline!)}</div></th>
                  <th>{candidateLabel}<div className="meta">{formatModel(candidate!)}</div></th>
                  <th className="shift"><IntervalAxis /></th>
                  <th>{t("compare.col.change")}</th>
                </tr>
              </thead>
              <tbody>{METRICS.map(metric => {
                const before = metric.value(result.baseline_report);
                const after = metric.value(result.candidate_report);
                const beforeCi = metric.ci?.(result.baseline_report, locale);
                const afterCi = metric.ci?.(result.candidate_report, locale);
                const verdict = metric.useSignificance ? result.statistical_significance?.verdict : undefined;
                return <tr key={metric.key} className={verdict && `tone-${VERDICTS[verdict].tone}`}>
                  <td>{t(metric.key)}</td>
                  <td>{show(before, metric.kind, locale, t("common.naUpper"))}{beforeCi && <span className="meta ci-range"> {beforeCi}</span>}</td>
                  <td>{show(after, metric.kind, locale, t("common.naUpper"))}{afterCi && <span className="meta ci-range"> {afterCi}</span>}</td>
                  <td className="shift">{metric.kind === "rate" && <Shift before={before} after={after} />}</td>
                  <td><Delta before={before} after={after} kind={metric.kind} verdict={verdict} /></td>
                </tr>;
              })}</tbody>
            </table>
          </div>
          <p className="meta">{t("compare.plainDifferences")}</p>
          {(baseline!.provider === "mock" || candidate!.provider === "mock") && <p className="meta">{t("compare.mockLatencyNote")}</p>}
          </div>

          {!!categories.length && <div>
            <h3 className="section-title">{t("compare.passRateByCategory")}</h3>
            <div className="table-wrap">
              <table>
                <thead><tr><th>{t("compare.col.category")}</th><th>{baselineLabel}</th><th>{candidateLabel}</th>
                  <th className="shift"><IntervalAxis /></th><th>{t("compare.col.change")}</th></tr></thead>
                <tbody>{categories.map(category => {
                  const before = categoryRate(result.baseline_report, category);
                  const after = categoryRate(result.candidate_report, category);
                  return <tr key={category}><td>{category}</td><td>{show(before, "rate", locale, t("common.naUpper"))}</td><td>{show(after, "rate", locale, t("common.naUpper"))}</td>
                    <td className="shift"><Shift before={before} after={after} /></td>
                    <td><Delta before={before} after={after} kind="rate" /></td></tr>;
                })}</tbody>
              </table>
            </div>
          </div>}

          <div className="split">
            <CaseList title={t("compare.regressions")} items={result.case_changes.regressions} runs={[baseline!, candidate!]} empty={t("compare.regressionsEmpty")} />
            <CaseList title={t("compare.improvements")} items={result.case_changes.improvements} runs={[baseline!, candidate!]} empty={t("compare.improvementsEmpty")} />
          </div>
        </>}
      </section>}
    </main>
  );
}
