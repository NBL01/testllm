"use client";

import type { TestCaseRow } from "@/lib/types";
import { useLocale } from "@/app/LocaleProvider";
import { ruleBody, RuleFields, ruleOf, type Rule } from "@/app/RuleFields";

export type CaseDraft = Rule & { id: string; category: string; prompt: string; status: string; saved?: TestCaseRow };

export function toDraft(row: TestCaseRow): CaseDraft {
  return { ...ruleOf(row), id: row.id, category: row.category, prompt: row.prompt, status: row.status ?? "approved", saved: row };
}

export function newDraft(taken: Set<string>, category = ""): CaseDraft {
  let number = taken.size + 1;
  while (taken.has(`case-${number}`)) number += 1;
  return { id: `case-${number}`, category, prompt: "", status: "approved", oracle_type: "exact_match", expected_answer: "", options: "{}" };
}

/** Null while the options of its rule are not a JSON object. */
export function toCase({ id, category, prompt, status, saved, ...rule }: CaseDraft): TestCaseRow | null {
  const body = ruleBody(rule);
  return body && { ...saved, id, category, prompt, ...(status !== (saved?.status ?? "approved") && { status }), ...body };
}

export function CaseFields({ draft, oracleTypes, onChange }: { draft: CaseDraft; oracleTypes: string[]; onChange: (change: Partial<CaseDraft>) => void }) {
  const { t } = useLocale();
  return <div className="form-grid">
    <label className="wide">{t("sets.question")}<textarea rows={3} value={draft.prompt} onChange={event => onChange({ prompt: event.target.value })} /></label>
    <RuleFields rule={draft} oracleTypes={oracleTypes} onChange={onChange} />
    <label>{t("sets.category")}
      <input className="input" value={draft.category} onChange={event => onChange({ category: event.target.value })} />
      <span className="meta">{t("sets.categoryHint")}</span>
    </label>
    <label>{t("sets.status")}
      <select value={draft.status} onChange={event => onChange({ status: event.target.value })}>
        <option value="approved">{t("sets.status.approved")}</option>
        <option value="draft">{t("sets.status.draft")}</option>
        <option value="archived">{t("sets.status.archived")}</option>
      </select>
    </label>
  </div>;
}

/** What saveTestSet takes from an uploaded file; the server checks encoding and rows. */
export async function fileSource(file: File) {
  return { content: await file.text(), format: file.name.toLowerCase().endsWith(".csv") ? "csv" : "jsonl" };
}

export function FileField({ onPick }: { onPick: (file: File | null) => void }) {
  const { t } = useLocale();
  return <label>{t("sets.file")}
    <input type="file" accept=".jsonl,.csv" onChange={event => onPick(event.target.files?.[0] ?? null)} />
    <span className="meta">{t("sets.fileHint")}</span>
  </label>;
}
