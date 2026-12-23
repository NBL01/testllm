"use client";

import Link from "next/link";
import { useState } from "react";
import { listTestSets, saveTestSet } from "@/lib/api";
import { testSetHref } from "@/lib/format";
import { useRemoteResource } from "@/lib/useRemoteResource";
import { useLocale } from "@/app/LocaleProvider";
import type { EvaluationJob, TestSet } from "@/lib/types";

/** Keeps the cases of a job, with the rules corrected on this page, as a test set or as the next version of the one it used. */
export function SaveAsTestSet({ job }: { job: EvaluationJob }) {
  const { t } = useLocale();
  const [open, setOpen] = useState(false);
  const [typed, setTyped] = useState<string | null>(null);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState<TestSet | null>(null);
  const sets = useRemoteResource(open ? "test-sets" : null, listTestSets, saved?.version ?? 0);
  const used = sets.data?.find(set => job.input_path.startsWith(`set:${set.name}@`));
  const name = typed ?? used?.name ?? "";
  const updates = !!used && name.trim() === used.name;

  async function save() {
    setError("");
    setSaved(null);
    setBusy(true);
    try {
      setSaved(await saveTestSet({ name: name.trim(), based_on: updates ? used.version : 0, note: note.trim(), job_id: job.job_id }));
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : String(failure));
    } finally {
      setBusy(false);
    }
  }

  return <details className="notes" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>{t("sets.fromJob")}</summary>
    <div className="form-grid">
      <label>{t("sets.name")}<input className="input" maxLength={80} value={name} onChange={event => setTyped(event.target.value)} />
        <span className="meta">{updates ? t("sets.fromJobUpdates", { version: used.version + 1 }) : t("sets.fromJobNew")}</span></label>
      <label>{t("sets.note")}<input className="input" maxLength={500} value={note} placeholder={t("sets.notePlaceholder")} onChange={event => setNote(event.target.value)} /></label>
      <div className="btn-row wide"><button className="btn btn-secondary" type="button" disabled={busy || sets.loading || !name.trim()} onClick={() => void save()}>{t("sets.fromJobSave")}</button></div>
    </div>
    {(error || sets.error) && <p className="error" role="alert">{error || sets.error}</p>}
    {saved && <p className="success" role="status">{t("sets.saved", { version: saved.version })} <Link href={testSetHref(saved.name)}>{saved.name}</Link></p>}
  </details>;
}
