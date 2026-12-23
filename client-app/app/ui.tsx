"use client";

import type { HTMLAttributes, ReactNode } from "react";
import { useLocale } from "@/app/LocaleProvider";
import { formatPercent, rateTone } from "@/lib/format";
import { translateStatus } from "@/lib/i18n";

/** Shared building blocks; styles live in globals.css. */

export function PageHeader({ title, subtitle, back, badge, children }: {
  title: ReactNode; subtitle?: ReactNode; back?: ReactNode; badge?: ReactNode; children?: ReactNode;
}) {
  return (
    <section className="hero">
      <div>
        {back}
        <div className="hero-title"><h1>{title}</h1>{badge}</div>
        {subtitle && <p>{subtitle}</p>}
      </div>
      {children && <div className="btn-row">{children}</div>}
    </section>
  );
}

export function JobStatus({ status }: { status: string }) {
  const { locale } = useLocale();
  return <span className={`job-status status-${status}`}>{translateStatus(status, locale)}</span>;
}

/** Whether an attempt passed; `label` replaces "failed" when the failure has a name. */
export function Outcome({ passed, label }: { passed: boolean; label?: string }) {
  const { t } = useLocale();
  return <span className={passed ? "outcome outcome-pass" : "outcome outcome-fail"}>{label ?? t(passed ? "detail.evidence.passed" : "detail.evidence.failed")}</span>;
}

type MeterProps = {
  rate: number;
  /** "auto" colours a pass rate (red/amber/green); "neutral" is for shares that are not pass rates. */
  tone?: "auto" | "neutral" | "brand";
  small?: boolean;
  /** Exposes the meter as a progressbar; otherwise it is decorative next to a printed value. */
  progress?: { label: string; now: number; max: number };
};

export function Meter({ rate, tone = "auto", small = false, progress }: MeterProps) {
  const fill = tone === "neutral" ? "bar-fill tone-neutral" : tone === "brand" ? "bar-fill" : rateTone(rate);
  const a11y = progress
    ? { role: "progressbar", "aria-label": progress.label, "aria-valuemin": 0, "aria-valuemax": progress.max, "aria-valuenow": progress.now }
    : { "aria-hidden": true };
  return (
    <div className={small ? "bar-track mini-bar" : "bar-track"} {...a11y}>
      <div className={fill} style={{ width: `${Math.max(0, Math.min(1, rate)) * 100}%` }} />
    </div>
  );
}

type VerdictTone = "good" | "bad" | "warn" | "neutral";
const VERDICT_MARKS: Record<VerdictTone, string> = { good: "✓", bad: "!", warn: "?", neutral: "=" };

/** The answer a page exists to give; `tone` only restates what the API decided. */
export function VerdictBanner({ tone, title, children }: { tone: VerdictTone; title: string; children?: ReactNode }) {
  return (
    <div className={`verdict verdict-${tone}`} role="status">
      <span className="verdict-mark" aria-hidden="true">{VERDICT_MARKS[tone]}</span>
      <div className="verdict-body"><h2>{title}</h2>{children}</div>
    </div>
  );
}

type Domain = { min?: number; max?: number };
const RATE_TICKS = [0, 0.25, 0.5, 0.75, 1];
const position = (value: number, min: number, max: number) => `${Math.max(0, Math.min(1, (value - min) / (max - min))) * 100}%`;

/** Estimate dot with its interval, or its way `from` an earlier value; decorative, because the numbers are always printed next to it. */
export function Interval({ value, low, high, from, band, muted = false, ticks = RATE_TICKS, min = 0, max = 1 }: Domain & {
  value: number; low?: number | null; high?: number | null; from?: number; band?: number; muted?: boolean; ticks?: number[];
}) {
  const span = (from: number, to: number) => ({ left: position(from, min, max), right: `calc(100% - ${position(to, min, max)})` });
  return (
    <div className={["interval", muted && "interval-muted", from !== undefined && "interval-shift"].filter(Boolean).join(" ")} aria-hidden="true">
      {band !== undefined && <span className="interval-band" style={span(-band, band)} />}
      {ticks.map(tick => <span key={tick} className={min < 0 && tick === 0 ? "interval-tick zero" : "interval-tick"} style={{ left: position(tick, min, max) }} />)}
      {low != null && high != null && <span className="interval-range" style={span(low, high)} />}
      {from !== undefined && <>
        <span className="interval-range" style={span(Math.min(from, value), Math.max(from, value))} />
        <span className="interval-dot interval-from" style={{ left: position(from, min, max) }} />
      </>}
      <span className="interval-dot" style={{ left: position(value, min, max) }} />
    </div>
  );
}

export function IntervalAxis({ ticks = [0, 0.5, 1], min = 0, max = 1, format = formatPercent }: Domain & {
  ticks?: number[]; format?: (value: number) => string;
}) {
  return <div className="interval-axis" aria-hidden="true">
    {ticks.map(tick => <span key={tick} style={{ left: position(tick, min, max) }}>{format(tick)}</span>)}
  </div>;
}

export function Pager({ offset, count, total, pageSize, loading = false, onPage }: {
  offset: number; count: number; total: number; pageSize: number; loading?: boolean; onPage: (offset: number) => void;
}) {
  const { t } = useLocale();
  if (!total) return null;
  return (
    <div className="pager">
      <p className="meta">{t("common.showing", { start: count ? offset + 1 : 0, end: count ? offset + count : 0, total })}</p>
      {total > pageSize && <div className="btn-row">
        <button className="btn btn-secondary" type="button" disabled={loading || offset === 0}
          onClick={() => onPage(Math.max(0, offset - pageSize))}>{t("common.previous")}</button>
        <button className="btn btn-secondary" type="button" disabled={loading || offset + count >= total}
          onClick={() => onPage(offset + pageSize)}>{t("common.next")}</button>
      </div>}
    </div>
  );
}

export function Notice({ tone, title, children, ...rest }: {
  tone: "error" | "success"; title?: ReactNode; children?: ReactNode;
} & HTMLAttributes<HTMLDivElement>) {
  return (
    <div className={`notice notice-${tone}`} {...rest}>
      {title && <strong className={tone}>{title}</strong>}
      {children}
    </div>
  );
}
