"use client";

import { Suspense } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { compareRuns, getJob, listJobs } from "@/lib/api";
import { ApiClientError } from "@/lib/apiClient";
import { formatConfidenceInterval, formatDate, formatModel, formatMs, formatPercent, formatPValue, jobHref } from "@/lib/format";
import { translateCompareIssue, type Locale, type TranslationKey } from "@/lib/i18n";
import { useRemoteResource } from "@/lib/useRemoteResource";
import { useLocale } from "@/app/LocaleProvider";
import { PageHeader, StatusPill } from "@/app/ui";
import type { CaseChange, EvaluationJob, MetricsReport, RunComparison, StatisticalSignificance } from "@/lib/types";

type Outcome = { comparable: true; data: RunComparison } | { comparable: false; issues: string[] };

type MetricRow = {
  key: TranslationKey;
  value: (report: MetricsReport) => number | null | undefined;
  ci?: (report: MetricsReport, locale: Locale) => string | null;
  useSignificance?: boolean;
  kind: "rate" | "ms";
  higherIsBetter: boolean;
};

const METRICS: MetricRow[] = [
  {
    key: "compare.metric.passRate",
    value: report => report.accuracy,
    ci: (report, locale) => formatConfidenceInterval(report.pass_rate_ci_low, report.pass_rate_ci_high, 1, locale),
    useSignificance: true,
    kind: "rate",
    higherIsBetter: true
  },
  { key: "compare.metric.passHatK", value: report => report.pass_hat_k, kind: "rate", higherIsBetter: true },
  { key: "compare.metric.passAtK", value: report => report.pass_at_k, kind: "rate", higherIsBetter: true },
  { key: "compare.metric.schemaPassRate", value: report => report.schema_pass_rate, kind: "rate", higherIsBetter: true },
  { key: "compare.metric.latencyP50", value: report => report.p50_latency_ms, kind: "ms", higherIsBetter: false },
  { key: "compare.metric.latencyP95", value: report => report.p95_latency_ms, kind: "ms", higherIsBetter: false }
];

function signedPercent(rate: number, locale: Locale): string {
  return `${rate > 0 ? "+" : ""}${formatPercent(rate, 1, locale)}`;
}

function verdictKey(verdict: StatisticalSignificance["verdict"]): TranslationKey {
  if (verdict === "improved") return "compare.verdict.improved";
  if (verdict === "regressed") return "compare.verdict.regressed";
  if (verdict === "inconclusive") return "compare.verdict.inconclusive";
  return "compare.verdict.withinNoise";
}

function show(value: number | null | undefined, kind: MetricRow["kind"], locale: Locale, naUpper: string): string {
  if (value == null || !Number.isFinite(value)) return naUpper;
  return kind === "rate" ? formatPercent(value, 1, locale) : formatMs(value, locale);
}

function Delta({
  before,
  after,
  kind,
  higherIsBetter,
  withinNoise = false
}: {
  before?: number | null;
  after?: number | null;
  kind: MetricRow["kind"];
  higherIsBetter: boolean;
  withinNoise?: boolean;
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
  if (withinNoise) return <span className="delta-neutral">{text} · {t("compare.withinNoise")}</span>;
  return <span className={(diff > 0) === higherIsBetter ? "delta-good" : "delta-bad"}>{text}</span>;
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

function CaseList({ title, items, empty }: { title: string; items: CaseChange[]; empty: string }) {
  return (
    <div>
      <h3 className="section-title">{title} ({items.length})</h3>
      {items.length ? <ul className="case-list">{items.map(item => (
        <li key={item.test_case_id}>
          <strong>{item.test_case_id}</strong> <span className="meta">{item.category}</span>
          <span className="case-move">{item.baseline_passed}/{item.attempts} → {item.candidate_passed}/{item.attempts}</span>
        </li>
      ))}</ul> : <p className="meta">{empty}</p>}
    </div>
  );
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

  const picker = (label: string, value: string, onChange: (id: string) => void, errorMsg?: string | null) => (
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
          {picker(t("compare.baseline"), baselineId, id => updateSelection(id, candidateId), baselineError)}
          {picker(t("compare.candidate"), candidateId, id => updateSelection(baselineId, id), candidateError)}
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

      {ready && <section className="panel" aria-live="polite">
        {comparison.loading && !outcome && <p className="meta">{t("compare.comparing")}</p>}
        {comparison.error && <p className="error" role="alert">{t("compare.comparisonError")} {comparison.error}</p>}
        {outcome && !outcome.comparable && <div role="alert">
          <h2>{t("compare.notComparable")}</h2>
          <p>{t("compare.notComparableIntro")}</p>
          <ul>{outcome.issues.map(issue => <li key={issue}>{translateCompareIssue(issue, locale)} <code className="meta">{issue}</code></li>)}</ul>
        </div>}
        {result && <>
          <div className="panel-head">
            <h2>{t("compare.results")}</h2>
            <StatusPill status="completed" label={t("compare.comparablePill")} />
          </div>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>{t("compare.col.metric")}</th>
                  <th>{t("compare.baseline")}<div className="meta">{formatModel(baseline!)}</div></th>
                  <th>{t("compare.candidate")}<div className="meta">{formatModel(candidate!)}</div></th>
                  <th>{t("compare.col.change")}</th>
                </tr>
              </thead>
              <tbody>{METRICS.map(metric => {
                const before = metric.value(result.baseline_report);
                const after = metric.value(result.candidate_report);
                const beforeCi = metric.ci?.(result.baseline_report, locale);
                const afterCi = metric.ci?.(result.candidate_report, locale);
                const withinNoise = Boolean(
                  metric.useSignificance && ["within_noise", "inconclusive"].includes(result.statistical_significance?.verdict ?? "")
                );
                return <tr key={metric.key}>
                  <td>{t(metric.key)}</td>
                  <td>{show(before, metric.kind, locale, t("common.naUpper"))}{beforeCi && <span className="meta ci-range"> {beforeCi}</span>}</td>
                  <td>{show(after, metric.kind, locale, t("common.naUpper"))}{afterCi && <span className="meta ci-range"> {afterCi}</span>}</td>
                  <td><Delta before={before} after={after} kind={metric.kind} higherIsBetter={metric.higherIsBetter} withinNoise={withinNoise} /></td>
                </tr>;
              })}</tbody>
            </table>
          </div>
          {(baseline!.provider === "mock" || candidate!.provider === "mock") && <p className="meta">{t("compare.mockLatencyNote")}</p>}

          {!!categories.length && <>
            <h3 className="section-title">{t("compare.passRateByCategory")}</h3>
            <div className="table-wrap">
              <table>
                <thead><tr><th>{t("compare.col.category")}</th><th>{t("compare.baseline")}</th><th>{t("compare.candidate")}</th><th>{t("compare.col.change")}</th></tr></thead>
                <tbody>{categories.map(category => {
                  const before = categoryRate(result.baseline_report, category);
                  const after = categoryRate(result.candidate_report, category);
                  return <tr key={category}><td>{category}</td><td>{show(before, "rate", locale, t("common.naUpper"))}</td><td>{show(after, "rate", locale, t("common.naUpper"))}</td>
                    <td><Delta before={before} after={after} kind="rate" higherIsBetter /></td></tr>;
                })}</tbody>
              </table>
            </div>
          </>}

          {result.statistical_significance && (
            <p className="noise-note meta">
              <strong>{t(verdictKey(result.statistical_significance.verdict))}</strong>{" "}
              {t("compare.significanceDetail", {
                pValue: formatPValue(result.statistical_significance.p_value, locale),
                improved: result.statistical_significance.improved_cases,
                regressed: result.statistical_significance.regressed_cases,
                discordant: result.statistical_significance.discordant_pairs,
                pairWord: result.statistical_significance.discordant_pairs === 1 ? t("compare.pairSingular") : t("compare.pairPlural")
              })}
              {result.paired_difference && <>
                <br />
                {t("compare.pairedDifference", {
                  diff: signedPercent(result.paired_difference.mean, locale),
                  low: signedPercent(result.paired_difference.ci_low, locale),
                  high: signedPercent(result.paired_difference.ci_high, locale),
                  mde: formatPercent(result.paired_difference.mde, 1, locale)
                })}{" "}
                {result.paired_difference.cases_needed != null && t("compare.casesNeeded", {
                  cases: result.paired_difference.cases_needed,
                  effect: formatPercent(result.paired_difference.min_effect, 0, locale)
                })}
              </>}
            </p>
          )}

          <div className="compare-grid">
            <CaseList title={t("compare.regressions")} items={result.case_changes.regressions} empty={t("compare.regressionsEmpty")} />
            <CaseList title={t("compare.improvements")} items={result.case_changes.improvements} empty={t("compare.improvementsEmpty")} />
          </div>
        </>}
      </section>}
    </main>
  );
}
