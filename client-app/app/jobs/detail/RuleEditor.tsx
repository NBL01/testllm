"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { regradeJob } from "@/lib/api";
import { formatPercent, jobHref } from "@/lib/format";
import { useLocale } from "@/app/LocaleProvider";
import { StatusPill } from "@/app/ui";
import type { EvaluationJob, RegradeResult } from "@/lib/types";

/** Edits one case's grading rule, tries it on the saved answers, and stores the outcome as a new job. */
export function RuleEditor({ job, caseId, oracleTypes }: { job: EvaluationJob; caseId: string; oracleTypes: string[] }) {
  const { locale, t } = useLocale();
  const router = useRouter();
  const current = job.dataset_snapshot?.find(item => item.id === caseId);
  const [oracleType, setOracleType] = useState(String(current?.oracle_type ?? ""));
  const [expected, setExpected] = useState(String(current?.expected_answer ?? ""));
  const [options, setOptions] = useState(JSON.stringify(current?.metadata ?? {}, null, 2));
  const [tried, setTried] = useState<{ rule: string; result: RegradeResult } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  if (!current || job.status !== "completed") return null;

  const rule = JSON.stringify([oracleType, expected, options]);
  const result = tried?.rule === rule ? tried.result : null;
  const others = result?.items.filter(item => item.test_case_id !== caseId).length ?? 0;

  async function grade(save: boolean) {
    setError("");
    let metadata: unknown;
    try { metadata = JSON.parse(options); } catch { metadata = null; }
    if (!metadata || typeof metadata !== "object" || Array.isArray(metadata)) return setError(t("rule.optionsInvalid"));
    setBusy(true);
    try {
      const outcome = await regradeJob(job.job_id, { save, edits: [{ test_case_id: caseId, oracle_type: oracleType, expected_answer: expected, metadata }] });
      if (outcome.job) router.push(jobHref(outcome.job.job_id));
      else setTried({ rule, result: outcome });
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : t("rule.failed"));
    } finally {
      setBusy(false);
    }
  }

  return <details className="notes">
    <summary>{t("rule.title")}</summary>
    <p className="meta">{t("rule.hint")}</p>
    <div className="form-grid">
      <label>{t("rule.type")}
        <select value={oracleType} onChange={event => setOracleType(event.target.value)}>
          {[...new Set([oracleType, ...oracleTypes])].map(type => <option key={type} value={type}>{type}</option>)}
        </select>
      </label>
      <label>{t("detail.expectedAnswer")}<textarea rows={4} value={expected} onChange={event => setExpected(event.target.value)} /></label>
      <label className="wide">{t("rule.options")}<textarea rows={8} spellCheck={false} value={options} onChange={event => setOptions(event.target.value)} /></label>
      <div className="btn-row wide">
        <button className="btn btn-secondary" type="button" disabled={busy} onClick={() => void grade(false)}>{t("rule.try")}</button>
        <button className="btn btn-primary" type="button" disabled={busy || !result} onClick={() => void grade(true)}>{t("rule.save")}</button>
      </div>
    </div>
    {error && <p className="error" role="alert">{error}</p>}
    {result && <div role="status">
      <p>{t("rule.outcome", {
        before: formatPercent(result.passed_before / result.attempts, 1, locale), after: formatPercent(result.passed_after / result.attempts, 1, locale)
      })}{others > 0 && ` ${t("rule.others", { count: others })}`}</p>
      {result.items.filter(item => item.test_case_id === caseId).map(item => <div key={item.attempt_index}>
        <p>{t("detail.evidence.attempt", { index: item.attempt_index })}{" "}
          <StatusPill status={item.was_correct ? "completed" : "failed"} label={t(item.was_correct ? "detail.evidence.passed" : "detail.evidence.failed")} />{" → "}
          <StatusPill status={item.is_correct ? "completed" : "failed"} label={t(item.is_correct ? "detail.evidence.passed" : "detail.evidence.failed")} />{" "}
          <span className="meta">{item.explanation}</span></p>
        <pre>{item.actual_answer ?? t("detail.noOutputRecorded")}</pre>
      </div>)}
    </div>}
  </details>;
}
