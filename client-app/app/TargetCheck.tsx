"use client";

import { API_BASE_URL, ApiClientError } from "@/lib/apiClient";
import { formatMs } from "@/lib/format";
import type { TargetCheckResult } from "@/lib/types";
import { useLocale, type LocaleContextValue } from "@/app/LocaleProvider";
import { Notice } from "@/app/ui";

export type UiError = {
  title: string;
  likelyCause: string;
  technicalDetail: string;
  suggestedCommand?: string;
};

export function toUiError(error: unknown, t: LocaleContextValue["t"]): UiError {
  if (error instanceof ApiClientError) {
    if (error.kind === "backend_unreachable") {
      return {
        title: t("newJob.err.backendUnreachableTitle"),
        likelyCause: t("newJob.err.backendUnreachableCause", { url: API_BASE_URL }),
        technicalDetail: `${error.detail} (request path: ${error.path})`,
        suggestedCommand: ".venv/bin/python -m uvicorn llm_reliability_analytics.main:app --app-dir src --reload"
      };
    }
    if (error.kind === "endpoint_not_found") {
      return {
        title: t("newJob.err.endpointNotFoundTitle"),
        likelyCause: t("newJob.err.endpointNotFoundCause"),
        technicalDetail: `404 on ${error.path}: ${error.detail}`
      };
    }
    if (error.kind === "validation_error") {
      return {
        title: t("newJob.err.validationTitle"),
        likelyCause: t("newJob.err.validationCause"),
        technicalDetail: `${error.status ?? 400}: ${error.detail}`
      };
    }
    return {
      title: t("newJob.err.requestFailedTitle"),
      likelyCause: t("newJob.err.requestFailedCause"),
      technicalDetail: `${error.status ?? t("common.na")}: ${error.detail}`
    };
  }
  return {
    title: t("newJob.err.unexpectedTitle"),
    likelyCause: t("newJob.err.unexpectedCause"),
    technicalDetail: error instanceof Error ? error.message : String(error)
  };
}

export type TargetCheck = { targetId: string; result?: TargetCheckResult; error?: UiError };

export function CheckOutcome({ check, locale, t }: { check: TargetCheck; locale: LocaleContextValue["locale"]; t: LocaleContextValue["t"] }) {
  const { result, error } = check;
  if (error) return <Notice tone="error" title={error.title} role="alert"><p className="meta"><code>{error.technicalDetail}</code></p></Notice>;
  if (!result) return <p className="meta" role="status">{t("newJob.testing")}</p>;
  return (
    <Notice tone={result.ok ? "success" : "error"} title={t(result.ok ? "newJob.checkOk" : "newJob.checkFailed")} role="status">
      <p className="meta">{t("newJob.checkLatency", { latency: formatMs(result.latency_ms, locale) })}</p>
      {result.error && <p className="error">{result.error_type}: {result.error}</p>}
      {Object.values(result.metadata?.missing ?? {}).map(problem => <p className="error" key={problem}>{problem}</p>)}
      <Reported reply={result} />
    </Notice>
  );
}

/** What a target replied: its answer, the sources and tool calls it reported, and the whole reply. */
export function Reported({ reply }: { reply: { output?: string | null; contexts?: unknown[] | null; tool_calls?: unknown[] | null; raw?: string | null } }) {
  const { t } = useLocale();
  const parts = [["newJob.checkOutput", reply.output], ["newJob.checkContexts", reply.contexts], ["newJob.checkToolCalls", reply.tool_calls]] as const;
  return <>
    {parts.map(([label, value]) => value != null && <div key={label}>
      <strong>{t(label)}</strong>
      <pre>{typeof value === "string" ? value : JSON.stringify(value, null, 2)}</pre>
    </div>)}
    {reply.raw != null && <details><summary>{t("newJob.checkRaw")}</summary><pre>{reply.raw}</pre></details>}
  </>;
}
