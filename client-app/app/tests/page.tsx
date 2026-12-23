"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";
import { getJobOptions, listTestSets, saveTestSet } from "@/lib/api";
import { formatDate, testSetHref } from "@/lib/format";
import { useRemoteResource } from "@/lib/useRemoteResource";
import { useLocale } from "@/app/LocaleProvider";
import { PageHeader } from "@/app/ui";
import { CaseFields, FileField, fileSource, newDraft, toCase } from "@/app/tests/CaseFields";

const SOURCES = ["file", "copy", "write"] as const;

export default function TestSetsPage() {
  const { locale, t } = useLocale();
  const sets = useRemoteResource("test-sets", listTestSets);
  return <main className="page">
    <PageHeader title={t("sets.title")} subtitle={t("sets.subtitle")} />
    <section className="panel">
      {sets.error && <p className="error" role="alert">{sets.error}</p>}
      {sets.loading && !sets.data && <p className="meta">{t("sets.loading")}</p>}
      {sets.data?.length === 0 && <p className="meta">{t("sets.empty")}</p>}
      {!!sets.data?.length && <div className="table-wrap" tabIndex={0} role="region" aria-label={t("sets.title")}>
        <table>
          <thead><tr><th>{t("sets.name")}</th><th>{t("sets.cases")}</th><th className="col-optional">{t("sets.lastChange")}</th></tr></thead>
          <tbody>{sets.data.map(set => <tr key={set.name}>
            <td><Link href={testSetHref(set.name)}><strong>{set.name}</strong></Link>
              <div className="meta">{t("sets.version", { version: set.version })} · {formatDate(set.created_at, locale)}</div></td>
            <td>{set.case_count}</td>
            <td className="col-optional">{set.note || <span className="meta">{t("sets.noNote")}</span>}</td>
          </tr>)}</tbody>
        </table>
      </div>}
    </section>
    <NewSet />
  </main>;
}

function NewSet() {
  const { t } = useLocale();
  const router = useRouter();
  const options = useRemoteResource("options", getJobOptions);
  const datasets = options.data?.datasets ?? [];
  const [name, setName] = useState("");
  const [source, setSource] = useState<(typeof SOURCES)[number]>("file");
  const [file, setFile] = useState<File | null>(null);
  const [copied, setCopied] = useState("");
  const [draft, setDraft] = useState(() => newDraft(new Set()));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const original = datasets.find(dataset => dataset.id === copied) ?? datasets[0];
  const ready = !!name.trim() && (source === "file" ? !!file : source === "copy" ? !!original : !!draft.prompt.trim() && !!draft.category.trim());

  async function create(event: FormEvent) {
    event.preventDefault();
    setError("");
    const written = toCase(draft);
    if (source === "write" && !written) return setError(t("rule.optionsInvalid"));
    setBusy(true);
    try {
      const saved = await saveTestSet({ name: name.trim(), based_on: 0,
        ...(source === "file" ? await fileSource(file!) : source === "copy" ? { input_path: original.input_path } : { cases: [written] }) });
      router.push(testSetHref(saved.name));
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : String(failure));
      setBusy(false);
    }
  }

  return <form className="panel grid" onSubmit={event => void create(event)}>
    <h2>{t("sets.new")}</h2>
    <fieldset className="choices">
      <legend>{t("sets.startFrom")}</legend>
      {SOURCES.map(item => <label className="checkbox-label" key={item}>
        <input type="radio" name="source" checked={source === item} onChange={() => setSource(item)} />{t(`sets.from.${item}`)}
      </label>)}
    </fieldset>
    <div className="form-grid">
      <label>{t("sets.name")}<input className="input" required maxLength={80} value={name} onChange={event => setName(event.target.value)} /></label>
      {source === "file" && <FileField onPick={setFile} />}
      {source === "copy" && <label>{t("sets.original")}
        <select value={original?.id ?? ""} onChange={event => setCopied(event.target.value)}>
          {datasets.map(dataset => <option key={dataset.id} value={dataset.id}>{dataset.label}</option>)}
        </select></label>}
    </div>
    {source === "write" && <CaseFields draft={draft} oracleTypes={options.data?.oracle_types ?? []} onChange={change => setDraft(previous => ({ ...previous, ...change }))} />}
    {(error || options.error) && <p className="error" role="alert">{error || options.error}</p>}
    <div className="btn-row"><button className="btn btn-primary" disabled={busy || !ready}>{t("sets.create")}</button></div>
  </form>;
}
