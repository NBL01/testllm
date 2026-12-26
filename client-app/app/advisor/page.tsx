"use client";

import { Suspense, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { createStudy, getJobOptions, getStudy, listStudies, startStudy } from "@/lib/api";
import { formatConfidenceInterval, formatDate, formatMs, formatPercent, formatTarget, jobHref } from "@/lib/format";
import type { TranslationKey } from "@/lib/i18n";
import type { SettingValues, Study, StudyRanking } from "@/lib/types";
import { useRemoteResource } from "@/lib/useRemoteResource";
import { useLocale } from "@/app/LocaleProvider";
import { SettingsFields } from "@/app/Settings";
import { Interval, IntervalAxis, JobStatus, Meter, PageHeader, VerdictBanner } from "@/app/ui";

const VERDICTS: Record<string, [tone: "good" | "neutral" | "warn", title: TranslationKey, text: TranslationKey]> = {
  clear_winner: ["good", "advisor.verdict.clearWinner", "advisor.verdict.clearWinnerText"],
  top_tier: ["neutral", "advisor.verdict.topTier", "advisor.verdict.topTierText"],
  insufficient_evidence: ["warn", "advisor.verdict.insufficient", "advisor.verdict.insufficientText"]
};
const STANDING_KEYS: Record<StudyRanking["standing"], TranslationKey> = {
  leader: "advisor.standing.leader", similar: "advisor.standing.similar",
  worse: "advisor.standing.worse", unresolved: "advisor.standing.unresolved", failed_calls: "advisor.standing.failedCalls"
};

type Candidate = { key: string; label: string; settings: SettingValues; body: Record<string, unknown> };

const studyHref = (studyId: string) => `/advisor/?id=${encodeURIComponent(studyId)}`;

export default function AdvisorPage() {
  return <Suspense fallback={null}><AdvisorRoute /></Suspense>;
}

function AdvisorRoute() {
  const studyId = useSearchParams().get("id") ?? "";
  return studyId ? <StudyView key={studyId} studyId={studyId} /> : <StudyForm />;
}

function StudyForm() {
  const { locale, t } = useLocale();
  const router = useRouter();
  const options = useRemoteResource("advisor-options", getJobOptions);
  const studies = useRemoteResource("studies", listStudies);
  const [picked, setPicked] = useState<string[]>([]);
  const [variants, setVariants] = useState<Candidate[]>([]);
  const [dataset, setDataset] = useState("");
  const [customPath, setCustomPath] = useState("");
  const [repeats, setRepeats] = useState(3);
  const [temperature, setTemperature] = useState<number | null>(null);
  const [limit, setLimit] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  const targets = options.data?.targets ?? [];
  const builtIn = options.data?.target_required ? [] : ["mock", "ollama"];
  const systems: Candidate[] = [
    ...targets.map(target => ({ key: target.id, label: formatTarget(target), settings: target.settings, body: { target_id: target.id } })),
    ...builtIn.flatMap(provider => (options.data?.models_by_provider[provider] ?? []).map(model => ({
      key: `${provider}/${model}`, label: `${provider} / ${model}`, settings: options.data?.settings_by_provider[provider] ?? {}, body: { provider, model_name: model } })))
  ];
  const candidates = [...systems, ...variants];
  const adjustable = systems.filter(item => Object.keys(item.settings).length);
  const datasets = options.data?.datasets ?? [];
  const preset = datasets.find(item => item.id === dataset) ?? datasets[0];
  const custom = dataset === "custom";
  const chosen = candidates.filter(item => picked.includes(item.key));

  async function submit() {
    if (!preset) return;
    setSaving(true);
    setError("");
    try {
      const study = await createStudy({
        candidates: chosen.map(item => item.body),
        repeat_count: repeats,
        ...(custom ? { input_path: customPath.trim() }
          : { input_path: preset.input_path, dataset_version: preset.dataset_version || null, evaluation_mode: preset.evaluation_mode }),
        ...(temperature === null ? {} : { temperature }),
        ...(limit ? { limit: Number(limit) } : {})
      });
      router.push(studyHref(study.study_id));
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : String(failure));
      setSaving(false);
    }
  }

  return (
    <main className="page">
      <PageHeader title={t("advisor.title")} subtitle={t("advisor.subtitle")} />
      <form className="panel grid" onSubmit={event => { event.preventDefault(); void submit(); }}>
        {options.error && <p className="error" role="alert">{options.error}</p>}
        <fieldset className="form-fields">
          <legend><strong>{t("advisor.candidates")}</strong></legend>
          <div className="options">{candidates.map(item => (
            <label className="option" key={item.key}>
              <input type="checkbox" checked={picked.includes(item.key)}
                onChange={event => setPicked(current => event.target.checked ? [...current, item.key] : current.filter(key => key !== item.key))} />
              {item.label}
            </label>
          ))}</div>
          {!!adjustable.length && <VariantForm systems={adjustable} onAdd={variant => {
            setVariants(current => [...current.filter(item => item.key !== variant.key), variant]);
            setPicked(current => [...current.filter(key => key !== variant.key), variant.key]);
          }} />}
          <p className="meta">{t(options.data?.target_required ? "advisor.candidatesTargets" : "advisor.candidatesBuiltIn")}</p>
        </fieldset>
        <div className="form-grid">
          <label>{t("advisor.dataset")}
            <select value={custom ? "custom" : preset?.id ?? ""} onChange={event => setDataset(event.target.value)}>
              {datasets.map(item => <option key={item.id} value={item.id}>{item.label}</option>)}
              <option value="custom">{t("advisor.customDataset")}</option>
            </select>
          </label>
          {custom && <label>{t("advisor.customPath")}
            <input className="input" required value={customPath} placeholder="data/raw/my_test_cases.jsonl"
              onChange={event => setCustomPath(event.target.value)} />
          </label>}
          <label>{t("advisor.repeats")}
            <input className="input" type="number" min={2} max={20} required value={repeats}
              onChange={event => setRepeats(event.target.valueAsNumber)} />
          </label>
          <label>{t("advisor.temperature")}
            <input className="input" type="number" min={0} step={0.1} required
              value={temperature ?? options.data?.defaults?.temperature ?? 0} onChange={event => setTemperature(event.target.valueAsNumber)} />
          </label>
          <label>{t("advisor.limit")}
            <input className="input" type="number" min={1} value={limit} onChange={event => setLimit(event.target.value)} />
          </label>
        </div>
        <p className="meta">{t("advisor.temperatureHint")}</p>
        {error && <p className="error" role="alert">{error}</p>}
        <div className="btn-row">
          <button className="btn btn-primary" type="submit" disabled={saving || chosen.length < 2}>{t("advisor.prepare")}</button>
          <span className="meta">{t(chosen.length < 2 ? "advisor.pickTwo" : "advisor.prepareHint")}</span>
        </div>
      </form>
      <section className="panel">
        <h2>{t("advisor.past")}</h2>
        {studies.error && <p className="error" role="alert">{studies.error}</p>}
        {studies.data?.length === 0 && <p className="meta">{t("advisor.none")}</p>}
        <div className="rows">{studies.data?.map(study => (
          <div className="row-line" key={study.study_id}>
            <Link href={studyHref(study.study_id)}><u>{study.candidates.join(", ")}</u></Link>{" "}
            <span className="meta">{study.dataset_version || study.input_path} · {formatDate(study.created_at, locale)}
              {study.open_jobs > 0 && ` · ${t("advisor.unfinished")}`}</span>
          </div>
        ))}</div>
      </section>
    </main>
  );
}

function VariantForm({ systems, onAdd }: { systems: Candidate[]; onAdd: (variant: Candidate) => void }) {
  const { t } = useLocale();
  const [base, setBase] = useState("");
  const [label, setLabel] = useState("");
  const [edits, setEdits] = useState<SettingValues>({});
  const system = systems.find(item => item.key === base) ?? systems[0];
  const settings = { ...system.settings, ...edits };
  const name = label.trim();
  return <details className="notes">
    <summary>{t("advisor.variant")}</summary>
    <div className="form-grid">
      <label>{t("advisor.variantOf")}
        <select value={system.key} onChange={event => { setBase(event.target.value); setEdits({}); }}>
          {systems.map(item => <option key={item.key} value={item.key}>{item.label}</option>)}
        </select>
      </label>
      <label>{t("advisor.variantLabel")}
        <input className="input" value={label} placeholder="prompt-2" onChange={event => setLabel(event.target.value)} />
        <span className="meta">{t("advisor.variantHint")}</span>
      </label>
      <SettingsFields values={settings} onChange={(key, value) => setEdits(current => ({ ...current, [key]: value }))} />
      <div className="btn-row wide"><button className="btn btn-secondary" type="button" disabled={!name} onClick={() => {
        onAdd({ key: `${system.key}#${name}`, label: `${system.label} · ${name}`, settings, body: { ...system.body, model_version: name, settings } });
        setLabel("");
      }}>{t("advisor.variantAdd")}</button></div>
    </div>
  </details>;
}

function StudyView({ studyId }: { studyId: string }) {
  const { t } = useLocale();
  const [refresh, setRefresh] = useState(0);
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState("");
  const [polling, setPolling] = useState(true);
  const resource = useRemoteResource(studyId, async () => {
    const loaded = await getStudy(studyId);
    setPolling(loaded.started && !loaded.finished);
    return loaded;
  }, refresh, polling ? 3000 : 0);
  const study = resource.data;

  async function start() {
    setStarting(true);
    setError("");
    try {
      await startStudy(studyId);
      setPolling(true);
      setRefresh(value => value + 1);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : String(failure));
    } finally {
      setStarting(false);
    }
  }

  return (
    <main className="page">
      <PageHeader title={t("advisor.studyTitle")} subtitle={study && t("advisor.studySubtitle", {
        dataset: study.dataset_version || study.input_path, cases: study.cases, repeats: study.repeat_count, temperature: study.temperature
      })}>
        <Link className="btn btn-secondary" href="/advisor">{t("advisor.newStudy")}</Link>
      </PageHeader>
      {(resource.error || error) && <p className="error" role="alert">{error || resource.error}</p>}
      {study && !study.started && <section className="panel grid">
        <p>{t("advisor.calls", { calls: study.total_calls, cases: study.cases, repeats: study.repeat_count, candidates: study.jobs.length })}</p>
        <div className="btn-row"><button className="btn btn-primary" type="button" disabled={starting} onClick={() => void start()}>{t("advisor.start")}</button></div>
      </section>}
      {study?.finished && <Verdict study={study} />}
      {study && <section className="panel">
        <h2>{t("advisor.jobs")}</h2>
        <div className="rows">{study.jobs.map(job => (
          <div key={job.job_id}>
            <div className="row-line"><JobStatus status={job.status} /> <Link href={jobHref(job.job_id)}><u>{job.label}</u></Link>{" "}
              <span className="meta">{job.provider} / {job.model_name}</span></div>
            {job.status === "running" && !!job.progress_total && <Meter tone="brand" rate={(job.progress_done ?? 0) / job.progress_total}
              progress={{ label: job.label, now: job.progress_done ?? 0, max: job.progress_total }} />}
            {job.failure_reason && <p className="error">{job.failure_reason}</p>}
          </div>
        ))}</div>
      </section>}
    </main>
  );
}

function Verdict({ study }: { study: Study }) {
  const { locale, t } = useLocale();
  const result = study.recommendation;
  const labels = Object.fromEntries(study.jobs.map(job => [job.job_id, job.label]));
  if (!result) return (
    <section className="panel">
      <VerdictBanner tone="warn" title={t("advisor.noVerdict")}><p>{study.issues.length ? t("advisor.issues", { issues: study.issues.join("; ") }) : t("advisor.noCompleted")}</p></VerdictBanner>
    </section>
  );
  const leader = result.ranking[0];
  const [tone, title, text] = VERDICTS[result.verdict];
  return (
    <section className="panel grid">
      <VerdictBanner tone={tone} title={t(title)}>
        <p>{t(text, { leader: labels[leader.id], names: result.top_tier.map(id => labels[id]).join(", ") })}</p>
        {result.preview && <p className="meta">{t("advisor.preview", { cases: result.cases })}</p>}
        {result.ranking.length < study.jobs.length && <p className="meta">{t("advisor.excluded")}</p>}
      </VerdictBanner>
      <div className="table-wrap" tabIndex={0} role="region" aria-label={t("advisor.ranking")}>
        <table className="ranking">
          <thead><tr>
            <th>{t("advisor.col.candidate")}</th><th>{t("advisor.col.passRate")}<IntervalAxis /></th><th>{t("advisor.col.allPass")}</th>
            <th>{t("advisor.col.p95")}</th><th>{t("advisor.col.why")}</th>
          </tr></thead>
          <tbody>{result.ranking.map(row => (
            <tr key={row.id}>
              <td>{row.rank}. <Link href={jobHref(row.id)}><u>{labels[row.id]}</u></Link></td>
              <td><Interval value={row.pass_rate} low={row.ci_low} high={row.ci_high} muted={row.standing === "worse"} />
                <strong>{formatPercent(row.pass_rate, 0, locale)}</strong>
                {row.ci_low !== null && row.ci_high !== null && <span className="meta"> {formatConfidenceInterval(row.ci_low, row.ci_high, 0, locale)}</span>}</td>
              <td>{row.pass_hat_k === null ? t("common.na") : formatPercent(row.pass_hat_k, 0, locale)}</td>
              <td>{formatMs(row.p95_latency_ms, locale)}</td>
              <td>{t(STANDING_KEYS[row.standing])}
                {row.failed_calls > 0 && <div className="meta">{t("advisor.failedCalls", { count: row.failed_calls })}</div>}
                {row.weakest && <div className="meta">{t("advisor.weakest", {
                  failed: row.weakest.failed_cases, cases: row.weakest.cases, category: row.weakest.category, error: row.weakest.error_type })}</div>}
                {row.rank > 1 && <Link href={`/compare?baseline=${leader.id}&candidate=${row.id}`}><u>{t("advisor.compare")}</u></Link>}</td>
            </tr>
          ))}</tbody>
        </table>
      </div>
      <p className="meta">{t("advisor.method", { effect: formatPercent(result.min_effect, 0, locale) })}</p>
    </section>
  );
}
