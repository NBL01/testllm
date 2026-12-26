"use client";

import Link from "next/link";
import { useEffect, useState, type ReactNode } from "react";
import { checkTarget, deleteConnection, getJobOptions, listConnections, saveConnection } from "@/lib/api";
import { API_BASE_URL } from "@/lib/apiClient";
import { configText, EMPTY_SETUP, keyVariable, settingSlots, setupOf, setupProblems, telemetryEnv, usesRecorder, usesTelemetry, type Setup, type SystemKind } from "@/lib/connect";
import { formatTarget } from "@/lib/format";
import type { TranslationKey } from "@/lib/i18n";
import { useRemoteResource } from "@/lib/useRemoteResource";
import { useLocale } from "@/app/LocaleProvider";
import { CheckOutcome, toUiError, type TargetCheck } from "@/app/TargetCheck";
import { Notice, PageHeader } from "@/app/ui";

/** One read, so a connection never shows as saved in one list and missing in the other. */
const load = () => Promise.all([getJobOptions(), listConnections()]);

const KINDS: [SystemKind, TranslationKey][] = [["api", "connect.kind.api"], ["model", "connect.kind.model"], ["python", "connect.kind.python"]];

function Copyable({ text, label }: { text: string; label: string }) {
  const { t } = useLocale();
  const [state, setState] = useState<"" | "connect.copied" | "connect.copyFailed">("");
  useEffect(() => setState(""), [text]);
  return <div>
    <pre aria-label={label}>{text}</pre>
    <div className="btn-row">
      <button className="btn btn-secondary" type="button" aria-label={`${t("connect.copy")}: ${label}`}
        onClick={() => void Promise.resolve().then(() => navigator.clipboard.writeText(text)).then(() => setState("connect.copied"), () => setState("connect.copyFailed"))}>
        {t("connect.copy")}</button>
      <span className="meta" role="status">{state && t(state)}</span>
    </div>
  </div>;
}

function Layer({ name, checked, disabled, onChange, note, children }: {
  name: "answers" | "recorder" | "telemetry"; checked: boolean; disabled?: boolean; onChange?: (on: boolean) => void; note?: string; children?: ReactNode;
}) {
  const { t } = useLocale();
  return <li className={checked ? "layer layer-on" : "layer"}>
    <label className="checkbox-label">
      <input type="checkbox" checked={checked} disabled={disabled} onChange={event => onChange?.(event.target.checked)} />
      <strong>{t(`connect.layer.${name}`)}</strong>{note && <span className="pill">{note}</span>}
    </label>
    <p>{t(`connect.layer.${name}.adds`)}</p>
    <p className="meta"><strong>{t("connect.drawback")}</strong> {t(`connect.layer.${name}.drawback`)}</p>
    {children}
  </li>;
}

export default function ConnectPage() {
  const { locale, t } = useLocale();
  const [setup, setSetup] = useState<Setup>(EMPTY_SETUP);
  const [origin, setOrigin] = useState(API_BASE_URL);
  const [reloads, setReloads] = useState(0);
  const [chosen, setChosen] = useState("");
  const [question, setQuestion] = useState("");
  const [check, setCheck] = useState<TargetCheck | null>(null);
  const [saving, setSaving] = useState(false);
  const [outcome, setOutcome] = useState<{ text: string; failed?: boolean } | null>(null);
  const options = useRemoteResource("options", load, reloads);
  useEffect(() => setOrigin(API_BASE_URL || window.location.origin), []);

  const [jobOptions, connections = []] = options.data ?? [];
  const targets = jobOptions?.targets ?? [];
  const targetId = targets.some(target => target.id === chosen) ? chosen
    : (targets.find(target => target.id === setup.id) ?? targets.find(target => target.provider !== "mock") ?? targets[0])?.id ?? "";
  const configured = targets.length > 0;
  const saved = connections.find(connection => connection.definition.id === setup.id);
  const inFile = !saved && targets.some(target => target.id === setup.id);
  const hasKey = setup.kind !== "python" && !!(setup.key.trim() || saved?.has_key);
  const problems = setupProblems(setup);
  const set = (change: Partial<Setup>) => { setSetup(previous => ({ ...previous, ...change })); setOutcome(null); };
  const field = (key: "id" | "url" | "answer" | "sources" | "tools" | "model" | "callable" | "keyHeader" | "upstream", placeholder?: string) => <label>
    {t(`connect.field.${key}`)}
    <input className="input" value={setup[key]} placeholder={placeholder} spellCheck={false} autoComplete="off"
      onChange={event => set({ [key]: event.target.value })} />
    <span className="meta">{t(key === "url" && setup.kind === "model" ? "connect.field.url.modelHint" : `connect.field.${key}.hint`)}</span>
  </label>;
  const checking = !!check && !check.result && !check.error;

  async function change(action: () => Promise<string>) {
    setSaving(true);
    try {
      setOutcome({ text: await action() });
    } catch (error) {
      setOutcome({ text: error instanceof Error ? error.message : String(error), failed: true });
    } finally {
      setSaving(false);
      setCheck(null);
      setReloads(value => value + 1);
    }
  }
  const save = () => change(async () => {
    await saveConnection(configText(setup, hasKey, true), setup.key);
    set({ key: "" });
    setChosen(setup.id);
    return t("connect.saved", { id: setup.id });
  });
  const remove = (id: string) => change(async () => {
    await deleteConnection(id);
    return t("connect.deleted", { id });
  });

  async function runCheck() {
    setCheck({ targetId });
    try {
      setCheck({ targetId, result: await checkTarget(targetId, { prompt: question.trim() || undefined }) });
    } catch (error) {
      setCheck({ targetId, error: toUiError(error, t) });
    }
  }

  return <main className="page">
    <PageHeader title={t("connect.title")} subtitle={t("connect.subtitle")}>
      <Link className="btn btn-secondary" href="/jobs">{t("connect.demoFirst")}</Link>
    </PageHeader>

    {connections.length > 0 && <section className="panel grid">
      <h2>{t("connect.savedList")}</h2>
      <ul className="saved-list">{connections.map(({ definition, has_key }) => <li key={definition.id}>
        <span><strong>{definition.id}</strong>{" "}
          <span className="meta">{definition.http?.url ?? definition.base_url ?? definition.python?.callable}{has_key && ` · ${t("connect.keySaved")}`}</span></span>
        <span className="btn-row">
          <button className="btn btn-secondary" type="button" disabled={saving} aria-label={`${t("connect.edit")}: ${definition.id}`}
            onClick={() => { set(setupOf({ definition, has_key })); setChosen(definition.id); }}>{t("connect.edit")}</button>
          <button className="btn btn-secondary" type="button" disabled={saving} aria-label={`${t("connect.delete")}: ${definition.id}`}
            onClick={() => { if (window.confirm(t("connect.deleteConfirm", { id: definition.id }))) void remove(definition.id); }}>{t("connect.delete")}</button>
        </span>
      </li>)}</ul>
    </section>}

    <section className="panel grid">
      <h2>1. {t("connect.step.system")}</h2>
      <fieldset className="choices">
        <legend>{t("connect.kind")}</legend>
        {KINDS.map(([kind, label]) => <label className="checkbox-label" key={kind}>
          <input type="radio" name="kind" checked={setup.kind === kind} onChange={() => set({ kind })} />{t(label)}
        </label>)}
      </fieldset>
      {setup.kind === "model" && <p className="meta">{t("connect.kind.model.hint")}</p>}
      <div className="form-grid">
        {field("id")}
        {setup.kind === "python" ? field("callable", "my_adapter:answer")
          : field("url", setup.kind === "api" ? "http://127.0.0.1:9000/ask" : "http://127.0.0.1:8001/v1")}
        {setup.kind === "model" && field("model", "llama-3.1-8b-instruct")}
        {setup.kind === "api" && <>
          <label className="wide">{t("connect.field.body")}
            <textarea rows={3} spellCheck={false} value={setup.body} onChange={event => set({ body: event.target.value })} />
            <span className="meta">{t("connect.field.body.hint", { slot: "{{prompt}}", session: "{{session_id}}", setting: "{{top_k}}" })}</span></label>
          {settingSlots(setup).map(name => <label key={name} className={name === "system_prompt" ? "wide" : undefined}>{t("connect.field.default", { name })}
            <textarea rows={1} value={setup.defaults[name] ?? ""} spellCheck={false}
              onChange={event => set({ defaults: { ...setup.defaults, [name]: event.target.value } })} />
            <span className="meta">{t("connect.field.default.hint")}</span></label>)}
          {field("answer")}
          {field("sources", "sources")}
          {field("tools", "tool_calls")}
          {(setup.sources || setup.tools) && <label className="checkbox-label wide">
            <input type="checkbox" checked={setup.missingIsEmpty} onChange={event => set({ missingIsEmpty: event.target.checked })} />{t("connect.field.missingIsEmpty")}
          </label>}
        </>}
        {setup.kind !== "python" && <label>{t("connect.field.key")}
          <input className="input" type="password" value={setup.key} autoComplete="new-password" onChange={event => set({ key: event.target.value })} />
          <span className="meta">{t(saved?.has_key ? "connect.field.key.savedHint" : "connect.field.key.hint")}</span></label>}
        {setup.kind === "api" && hasKey && field("keyHeader", "X-API-Key")}
      </div>
    </section>

    <section className="panel grid">
      <h2>2. {t("connect.step.layers")}</h2>
      <ul className="layers">
        <Layer name="answers" checked disabled note={t("connect.alwaysOn")} />
        <Layer name="recorder" checked={usesRecorder(setup)} disabled={setup.kind === "model"} onChange={recorder => set({ recorder })}
          note={setup.kind === "model" ? t("connect.notForModels") : undefined}>
          {usesRecorder(setup) && field("upstream")}
        </Layer>
        <Layer name="telemetry" checked={usesTelemetry(setup)} disabled={setup.kind === "model"} onChange={telemetry => set({ telemetry })}
          note={setup.kind === "model" ? t("connect.notForModels") : undefined} />
      </ul>
    </section>

    <section className="panel grid">
      <h2>3. {t("connect.step.setUp")}</h2>
      {problems.length > 0 ? <div role="status"><p>{t("connect.fillIn")}</p><ul>{problems.map(key => <li key={key}>{t(key)}</li>)}</ul></div> : <>
        {inFile ? <p>{t("connect.inFile", { id: setup.id })}</p> : <div className="btn-row">
          <button className="btn btn-primary" type="button" disabled={saving || !options.data} onClick={() => void save()}>{t("connect.save")}</button>
          {saved && !outcome && <span className="meta">{t("connect.replaces", { id: setup.id })}</span>}
        </div>}
        {(usesRecorder(setup) || usesTelemetry(setup)) && <ul className="setup-steps">
          {usesRecorder(setup) && <li><p>{t("connect.do.address", { from: setup.upstream })}</p>
            <Copyable label={t("connect.recorderAddress")} text={`${origin}/recorder/${setup.id}`} />
            <p className="meta">{t("connect.do.addressHint")}</p></li>}
          {usesTelemetry(setup) && <li><p>{t("connect.do.telemetry")}</p>
            <Copyable label={t("connect.telemetryEnv")} text={telemetryEnv(origin, setup.id)} />
            <p className="meta">{t("connect.do.telemetryHint")}</p></li>}
        </ul>}
        <details className="notes" open={inFile}>
          <summary>{t("connect.file")}</summary>
          <ol className="setup-steps">
            <li><p>{t(inFile ? "connect.do.replace" : jobOptions?.target_required ? "connect.do.add" : "connect.do.create", { id: setup.id })}</p>
              <Copyable label="llmrel.yaml" text={configText(setup, hasKey, !jobOptions?.target_required)} /></li>
            {hasKey && <li><p>{t("connect.do.key", { name: keyVariable(setup.id) })}</p></li>}
            {!jobOptions?.target_required && <li><p>{t("connect.do.start")}</p><Copyable label={t("connect.command")} text="llmrel serve --config llmrel.yaml" /></li>}
          </ol>
        </details>
      </>}
      {outcome && <Notice tone={outcome.failed ? "error" : "success"} title={outcome.text} role={outcome.failed ? "alert" : "status"} />}
    </section>

    <section className="panel grid">
      <h2>4. {t("connect.step.check")}</h2>
      {options.error && <p className="error" role="alert">{options.error}</p>}
      {!configured && !options.error && !options.loading && <p className="meta">{t("connect.nothingConfigured")}</p>}
      {configured && <div className="form-grid">
        <label>{t("newJob.target")}
          <select value={targetId} onChange={event => { setChosen(event.target.value); setCheck(null); }}>
            {targets.map(target => <option key={target.id} value={target.id}>{formatTarget(target)}</option>)}
          </select></label>
        <label>{t("connect.question")}
          <input className="input" value={question} onChange={event => setQuestion(event.target.value)} />
          <span className="meta">{t("connect.question.hint")}</span></label>
      </div>}
      <div className="btn-row">
        {configured && <button className="btn btn-primary" type="button" disabled={checking} onClick={() => void runCheck()}>{t("newJob.testConnection")}</button>}
        <button className="btn btn-secondary" type="button" disabled={options.loading} onClick={() => setReloads(value => value + 1)}>{t("connect.reload")}</button>
      </div>
      {check?.targetId === targetId && <>
        {check.result && <Seen result={check.result} />}
        <CheckOutcome check={check} locale={locale} t={t} />
        {check.result?.ok && <p><Link href="/jobs/new"><u>{t("guide.realRun")}</u></Link> <span className="meta">{t("connect.do.cases")}</span></p>}
      </>}
    </section>
  </main>;
}

/** Which layers delivered something for this one question. */
function Seen({ result }: { result: NonNullable<TargetCheck["result"]> }) {
  const { t } = useLocale();
  const { recorder, telemetry } = result.metadata ?? {};
  const rows: [TranslationKey, boolean, string][] = [
    ["connect.seen.answer", !!result.output, t(!result.ok ? "connect.seen.no" : result.output ? "connect.seen.yes" : "connect.seen.empty")],
    ["connect.seen.modelCalls", !!recorder?.model_calls && !recorder.problem,
      !recorder ? t("connect.seen.recorderOff") : recorder.problem ?? (recorder.model_calls ? String(recorder.model_calls) : t("connect.seen.noModelCalls"))],
    ["connect.seen.telemetry", !!telemetry?.spans && !telemetry.problem,
      !telemetry ? t("connect.seen.telemetryOff") : telemetry.problem ?? String(telemetry.spans)],
    ["connect.seen.tools", !!result.tool_calls?.length, result.tool_calls ? String(result.tool_calls.length) : t("connect.seen.unknown")],
    ["connect.seen.sources", !!result.contexts?.length, result.contexts ? String(result.contexts.length) : t("connect.seen.unknown")]
  ];
  return <ul className="seen" aria-label={t("connect.seen")}>
    {rows.map(([label, good, value]) => <li key={label} className={good ? "seen-yes" : undefined}><strong>{t(label)}</strong> <span>{value}</span></li>)}
  </ul>;
}
