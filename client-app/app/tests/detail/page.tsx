"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useMemo, useState } from "react";
import { getJobOptions, getTestSet, saveTestSet } from "@/lib/api";
import { saveJsonLines } from "@/lib/apiClient";
import { formatDate, testSetHref } from "@/lib/format";
import { useRemoteResource } from "@/lib/useRemoteResource";
import type { TestSetDetail } from "@/lib/types";
import { useLocale } from "@/app/LocaleProvider";
import { PageHeader, Pager } from "@/app/ui";
import { CaseFields, FileField, fileSource, newDraft, toCase, toDraft, type CaseDraft } from "@/app/tests/CaseFields";

const PAGE_SIZE = 25;

export default function TestSetPage() {
  return <Suspense fallback={null}><TestSetRoute /></Suspense>;
}

function TestSetRoute() {
  const { t } = useLocale();
  const router = useRouter();
  const params = useSearchParams();
  const name = params.get("name") ?? "";
  const version = params.get("version") ?? undefined;
  const [refresh, setRefresh] = useState(0);
  const [justSaved, setJustSaved] = useState(0);
  const saved = useRemoteResource(name ? JSON.stringify([name, version]) : null, () => getTestSet(name, version), refresh);
  const set = saved.data;
  return <main className="page">
    <PageHeader back={<Link href="/tests">← {t("sets.title")}</Link>} title={name} subtitle={set && t("sets.summary", { version: set.version, count: set.case_count })} />
    {saved.error && <p className="error" role="alert">{saved.error}</p>}
    {justSaved > 0 && <p className="success" role="status">{t("sets.saved", { version: justSaved })}</p>}
    {!set ? saved.loading && <p className="meta">{t("sets.loading")}</p>
      : <Editor key={`${set.version}/${set.versions[0].version}`} set={set} onSaved={next => {
        setJustSaved(next);
        setRefresh(value => value + 1);
        if (version) router.push(testSetHref(name));
      }} />}
  </main>;
}

function Editor({ set, onSaved }: { set: TestSetDetail; onSaved: (version: number) => void }) {
  const { locale, t } = useLocale();
  const router = useRouter();
  const options = useRemoteResource("options", getJobOptions);
  const [drafts, setDrafts] = useState(() => set.cases.map(toDraft));
  const [open, setOpen] = useState("");
  const [search, setSearch] = useState("");
  const [offset, setOffset] = useState(0);
  const [note, setNote] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const newest = set.versions[0].version;
  const before = useMemo(() => new Map(set.cases.map(row => [row.id, JSON.stringify(toDraft(row))])), [set]);
  const change = (draft: CaseDraft) => !before.has(draft.id) ? "added" : before.get(draft.id) !== JSON.stringify(draft) ? "edited" : null;
  const added = drafts.filter(draft => change(draft) === "added").length;
  const edited = drafts.filter(draft => change(draft) === "edited").length;
  const removed = set.cases.length - (drafts.length - added);
  const dirty = added + edited + removed > 0;
  const wanted = search.trim().toLowerCase();
  const found = wanted ? drafts.filter(draft => [draft.id, draft.category, draft.prompt, draft.expected_answer].some(text => text.toLowerCase().includes(wanted))) : drafts;
  const shown = found.slice(offset, offset + PAGE_SIZE);

  useEffect(() => {
    if (!dirty) return;
    const warn = (event: BeforeUnloadEvent) => event.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  function find(text: string) {
    setSearch(text);
    setOffset(0);
  }

  function add() {
    const draft = newDraft(new Set([...drafts.map(item => item.id), ...before.keys()]), drafts.at(-1)?.category);
    setSearch("");
    setOffset(Math.floor(drafts.length / PAGE_SIZE) * PAGE_SIZE);
    setDrafts([...drafts, draft]);
    setOpen(draft.id);
  }

  async function save(replacement?: File) {
    setError("");
    const cases = drafts.map(toCase);
    const unreadable = replacement ? undefined : drafts.find((_, index) => !cases[index]);
    if (unreadable) return setError(`${unreadable.id}: ${t("rule.optionsInvalid")}`);
    setBusy(true);
    try {
      onSaved((await saveTestSet({ name: set.name, based_on: newest, note: note.trim(), ...(replacement ? await fileSource(replacement) : { cases }) })).version);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : String(failure));
    } finally {
      setBusy(false);
    }
  }

  return <>
    <section className="panel grid">
      <div className="form-grid">
        <label>{t("sets.shownVersion")}
          <select value={set.version} disabled={dirty} onChange={event => router.push(testSetHref(set.name, Number(event.target.value)))}>
            {set.versions.map(item => <option key={item.version} value={item.version}>
              {[t("sets.version", { version: item.version }), formatDate(item.created_at, locale), item.note].filter(Boolean).join(" · ")}</option>)}
          </select>
        </label>
        <label>{t("sets.note")}<input className="input" maxLength={500} value={note} placeholder={t("sets.notePlaceholder")} onChange={event => setNote(event.target.value)} /></label>
      </div>
      {set.version !== newest && <p>{t("sets.oldVersion", { version: set.version, newest })}</p>}
      {dirty && <p className="meta" role="status">{t("sets.changes", { added, edited, removed })}</p>}
      {error && <p className="error" role="alert">{error}</p>}
      <div className="btn-row">
        <button className="btn btn-primary" type="button" disabled={busy || (!dirty && set.version === newest)} onClick={() => void save()}>{t("sets.save", { version: newest + 1 })}</button>
        {dirty ? <button className="btn btn-secondary" type="button" disabled={busy} onClick={() => { setDrafts(set.cases.map(toDraft)); setError(""); }}>{t("sets.discard")}</button> : <>
          {set.version === newest && <Link className="btn btn-secondary" href={`/jobs/new/?dataset=${encodeURIComponent(`set:${set.name}`)}`}>{t("sets.run")}</Link>}
          <button className="btn btn-secondary" type="button" onClick={() => saveJsonLines(set.cases, `${set.name}-v${set.version}.jsonl`)}>{t("sets.download")}</button>
        </>}
      </div>
      {!dirty && <details className="notes">
        <summary>{t("sets.replace")}</summary>
        <div className="form-grid"><FileField onPick={setFile} />
          <div className="btn-row"><button className="btn btn-secondary" type="button" disabled={busy || !file} onClick={() => void save(file!)}>{t("sets.replaceSave", { version: newest + 1 })}</button></div></div>
      </details>}
    </section>

    <section className="panel">
      <div className="toolbar">
        <input className="input search" type="search" aria-label={t("sets.search")} placeholder={t("sets.search")} value={search} onChange={event => find(event.target.value)} />
        <button className="btn btn-secondary" type="button" onClick={add}>{t("sets.add")}</button>
      </div>
      {!shown.length && <p className="meta">{t("sets.nothingFound")}</p>}
      <div className="evidence-list">{shown.map(draft => <details className="evidence" key={draft.id} open={open === draft.id}>
        <summary onClick={event => { event.preventDefault(); setOpen(open === draft.id ? "" : draft.id); }}>
          <strong>{draft.id}</strong>
          <span className="meta">{[draft.category, draft.oracle_type, draft.status !== "approved" && t(`sets.status.${draft.status === "draft" ? "draft" : "archived"}`),
            change(draft) && t(`sets.${change(draft)!}`)].filter(Boolean).join(" · ")}</span>
          <span className="case-prompt">{draft.prompt}</span>
        </summary>
        {open === draft.id && <div className="grid">
          <CaseFields draft={draft} oracleTypes={options.data?.oracle_types ?? []}
            onChange={part => setDrafts(previous => previous.map(item => item.id === draft.id ? { ...item, ...part } : item))} />
          <div className="btn-row"><button className="btn btn-secondary" type="button" onClick={() => setDrafts(previous => previous.filter(item => item.id !== draft.id))}>{t("sets.remove")}</button></div>
        </div>}
      </details>)}</div>
      <Pager offset={offset} count={shown.length} total={found.length} pageSize={PAGE_SIZE} onPage={setOffset} />
    </section>
  </>;
}
