"use client";

import type { JobTarget, SettingValue, SettingValues } from "@/lib/types";
import { useLocale } from "@/app/LocaleProvider";

export function useSettingLabel() {
  const { t } = useLocale();
  return (name: string) => name === "system_prompt" ? t("settings.systemPrompt") : name;
}

/** One input per setting the API accepts; the starting value decides its kind. */
export function SettingsFields({ values, onChange }: { values: SettingValues; onChange: (name: string, value: SettingValue) => void }) {
  const { t } = useLocale();
  const label = useSettingLabel();
  return <>{Object.entries(values).map(([name, value]) => {
    if (typeof value === "boolean") return <label className="checkbox-label" key={name}>
      <input type="checkbox" checked={value} onChange={event => onChange(name, event.target.checked)} />{label(name)}
    </label>;
    if (typeof value === "number") return <label key={name}>{label(name)}
      <input className="input" type="number" step="any" value={Number.isFinite(value) ? value : ""}
        onChange={event => onChange(name, event.target.valueAsNumber)} />
    </label>;
    return <label key={name} className="wide">{label(name)}
      <textarea rows={name === "system_prompt" ? 4 : 1} value={value} onChange={event => onChange(name, event.target.value)} />
      {name === "system_prompt" && <span className="meta">{t("settings.systemPromptHint")}</span>}
    </label>;
  })}</>;
}

/** Short values stay on the line; a long or many-line one opens. */
export function SettingText({ value }: { value: unknown }) {
  const { t } = useLocale();
  if (value === "" || value == null) return <span className="meta">{t("settings.none")}</span>;
  const text = String(value);
  if (text.length <= 60 && !text.includes("\n")) return <code>{text}</code>;
  return <details className="notes"><summary>{text.slice(0, 60).split("\n")[0]} …</summary><pre>{text}</pre></details>;
}

/** Names the generation settings of a job that this target never receives. */
export function NotSent({ target }: { target?: JobTarget }) {
  const { t } = useLocale();
  const names = [target?.not_sent?.includes("temperature") && t("newJob.temperature"),
    target?.not_sent?.includes("max_output_tokens") && t("newJob.maxOutputTokens")].filter(Boolean);
  return names.length ? <p className="meta">{t("newJob.notSent", { names: names.join(", ") })}</p> : null;
}
