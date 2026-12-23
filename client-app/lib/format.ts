import { getActiveLocale, translate, type Locale } from "./i18n";

/** Bar color tier for a 0-1 pass rate; the numeric value is always shown beside it. */
export function rateTone(rate: number): string {
  return rate < 0.5 ? "bar-fill tone-low" : rate < 0.8 ? "bar-fill tone-mid" : "bar-fill";
}

/** Model name with its user-set version label, unless the label is the "n/a" default. */
export function formatModel(job: { model_name: string; model_version?: string }): string {
  return job.model_version && job.model_version !== "n/a" ? `${job.model_name} · ${job.model_version}` : job.model_name;
}

/** Option text for a configured target: id, provider and model with its version label. */
export function formatTarget(target: { id: string; provider: string; model: string; model_version?: string }): string {
  return `${target.id} — ${target.provider} / ${formatModel({ model_name: target.model, model_version: target.model_version })}`;
}

export function formatPercent(rate: number, digits = 0, locale: Locale = getActiveLocale()): string {
  return Number.isFinite(rate) ? `${(rate * 100).toFixed(digits)}%` : translate(locale, "common.na");
}

export function formatDate(value: string | null | undefined, locale: Locale = getActiveLocale()): string {
  if (!value) return translate(locale, "common.na");
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime())
    ? value
    : parsed.toLocaleString(locale === "ru" ? "ru-RU" : "en-US", { dateStyle: "medium", timeStyle: "short" });
}

/** Milliseconds below a second, seconds above, so slow local models stay readable. */
export function formatMs(value: number | null | undefined, locale: Locale = getActiveLocale()): string {
  if (value == null || !Number.isFinite(value)) return translate(locale, "common.na");
  return value < 1000
    ? `${value.toFixed(0)} ${translate(locale, "common.ms")}`
    : `${(value / 1000).toFixed(1)} ${translate(locale, "common.s")}`;
}

export function formatConfidenceInterval(
  low: number | null | undefined,
  high: number | null | undefined,
  digits = 1,
  locale: Locale = getActiveLocale()
): string | null {
  if (low == null || high == null || !Number.isFinite(low) || !Number.isFinite(high)) return null;
  return `(${formatPercent(low, digits, locale)}–${formatPercent(high, digits, locale)})`;
}

export function formatPValue(p: number, locale: Locale = getActiveLocale()): string {
  if (!Number.isFinite(p)) return `p = ${translate(locale, "common.na")}`;
  return p < 0.001 ? "p < 0.001" : `p = ${p.toFixed(3)}`;
}

export function testSetHref(name: string, version?: number): string {
  return `/tests/detail/?name=${encodeURIComponent(name)}${version ? `&version=${version}` : ""}`;
}

/** Job detail is one static page; the job id travels in the query string. */
export function jobHref(jobId: string): string {
  return `/jobs/detail/?id=${encodeURIComponent(jobId)}`;
}
