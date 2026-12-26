import type { TranslationKey } from "./i18n";
import type { Connection } from "./types";

/** Turns the connection form into llmrel.yaml text and back; the server's loader stays the judge of what is valid. */

export type SystemKind = "api" | "model" | "python";

export type Setup = {
  id: string; kind: SystemKind;
  url: string; body: string; answer: string; sources: string; tools: string; missingIsEmpty: boolean;
  model: string; callable: string;
  /** Sent beside the text, never in it. */
  key: string; keyHeader: string;
  /** Default values of the settings, as typed; the names come from the slots in the request. */
  defaults: Record<string, string>;
  recorder: boolean; upstream: string; telemetry: boolean;
};

export const EMPTY_SETUP: Setup = {
  id: "my-assistant", kind: "api", url: "", body: '{"question": "{{prompt}}"}', answer: "answer", sources: "", tools: "", missingIsEmpty: false,
  model: "", callable: "", key: "", keyHeader: "", defaults: {}, recorder: false, upstream: "http://127.0.0.1:11434", telemetry: false
};

/** Slots the tester fills itself; every other slot is a setting and needs a default. */
const BUILT_IN = ["prompt", "seed", "session_id", "temperature", "max_tokens"];
export const settingSlots = (setup: Setup) => setup.kind !== "api" ? [] :
  [...new Set([...setup.body.matchAll(/\{\{(\w+)\}\}/g)].map(match => match[1]))].filter(name => !BUILT_IN.includes(name));

/** 5 and true keep their kind; everything else is text. */
const typed = (value: string) => /^(true|false|-?\d+(\.\d+)?)$/.test(value.trim()) ? value.trim() : JSON.stringify(value);

const isAddress = (value: string) => /^https?:\/\/[^\s?#@]+$/.test(value.trim());

export function setupProblems(setup: Setup): TranslationKey[] {
  const problems: TranslationKey[] = [];
  if (!/^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/.test(setup.id)) problems.push("connect.problem.id");
  if (setup.kind !== "python" && !isAddress(setup.url)) problems.push("connect.problem.url");
  if (setup.kind === "api") {
    if (!setup.answer.trim()) problems.push("connect.problem.answer");
    try {
      const body: unknown = JSON.parse(setup.body);
      if (!body || typeof body !== "object" || Array.isArray(body) || !setup.body.includes("{{prompt}}")) problems.push("connect.problem.body");
    } catch {
      problems.push("connect.problem.body");
    }
  }
  if (setup.kind === "api" && setup.keyHeader && !/^[A-Za-z0-9-]+$/.test(setup.keyHeader.trim())) problems.push("connect.problem.keyHeader");
  if (setup.kind === "model" && !setup.model.trim()) problems.push("connect.problem.model");
  if (setup.kind === "python" && !/^[A-Za-z_][\w.]*:[A-Za-z_]\w*$/.test(setup.callable.trim())) problems.push("connect.problem.callable");
  if (usesRecorder(setup) && !isAddress(setup.upstream)) problems.push("connect.problem.upstream");
  return problems;
}

/** A bare model has no tools to record. */
export const usesRecorder = (setup: Setup) => setup.recorder && setup.kind !== "model";

/** A bare model reports no steps either. */
export const usesTelemetry = (setup: Setup) => setup.telemetry && setup.kind !== "model";

/** What a system with OpenTelemetry needs to send its traces to the tester; only the trace settings are touched. */
export const telemetryEnv = (origin: string, id: string) => [
  "OTEL_TRACES_EXPORTER=otlp",
  `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=${origin}/telemetry/${id}/v1/traces`,
  "OTEL_EXPORTER_OTLP_TRACES_PROTOCOL=http/protobuf",
  "OTEL_BSP_SCHEDULE_DELAY=500"
].join("\n");

/** The environment variable that holds the key when the connection lives in a file. */
export const keyVariable = (id: string) => `${id.toUpperCase().replace(/[^A-Z0-9]+/g, "_").replace(/^(?=\d)/, "_")}_KEY`;

/** `hasKey`: a key is typed or already saved. `wholeFile` adds what a new llmrel.yaml needs around the target. */
export function configText(setup: Setup, hasKey: boolean, wholeFile: boolean): string {
  const text = (value: string) => JSON.stringify(value.trim()); // a JSON string is a valid YAML string
  const lines = [`  - id: ${text(setup.id)}`];
  if (setup.kind === "model") {
    lines.push("    provider: openai_compatible", `    model: ${text(setup.model)}`, `    base_url: ${text(setup.url)}`);
    if (hasKey) lines.push(`    api_key_env: ${keyVariable(setup.id)}`);
  } else {
    lines.push(`    provider: ${setup.kind === "api" ? "http" : "python"}`, `    model: ${text(setup.id)}`);
    if (usesRecorder(setup)) lines.push(`    recorder_upstream: ${text(setup.upstream)}`);
    if (usesTelemetry(setup)) lines.push("    telemetry_wait: 10");
    const slots = settingSlots(setup);
    if (slots.length) lines.push(`    settings: {${slots.map(name => `${name}: ${typed(setup.defaults[name] ?? "")}`).join(", ")}}`);
  }
  if (setup.kind === "python") lines.push("    python:", `      callable: ${text(setup.callable)}`);
  if (setup.kind === "api") {
    lines.push("    http:", `      url: ${text(setup.url)}`, `      body: ${JSON.stringify(JSON.parse(setup.body))}`,
      "      response:", `        output: ${text(setup.answer)}`);
    if (setup.sources.trim()) lines.push(`        contexts: ${text(setup.sources)}`);
    if (setup.tools.trim()) lines.push(`        tool_calls: ${text(setup.tools)}`);
    if (setup.missingIsEmpty && (setup.sources.trim() || setup.tools.trim())) lines.push("        missing_is_empty: true");
    if (hasKey) lines.push("      auth:", ...(setup.keyHeader.trim() ? ["        type: api_key", `        header: ${text(setup.keyHeader)}`] : ["        type: bearer"]),
      `        token_env: ${keyVariable(setup.id)}`);
  }
  const target = `${lines.join("\n")}\n`;
  return wholeFile ? `version: 1\ntargets:\n${target}` : target;
}

/** A saved connection back in the form; the key field stays empty. */
export function setupOf({ definition: { http, python, ...saved } }: Connection): Setup {
  return {
    ...EMPTY_SETUP, id: saved.id, kind: http ? "api" : python ? "python" : "model",
    url: http?.url ?? saved.base_url ?? "", body: http ? JSON.stringify(http.body) : EMPTY_SETUP.body, answer: http?.response.output ?? EMPTY_SETUP.answer,
    sources: http?.response.contexts ?? "", tools: http?.response.tool_calls ?? "", missingIsEmpty: http?.response.missing_is_empty ?? false,
    model: http || python ? "" : saved.model, callable: python?.callable ?? "", keyHeader: http?.auth?.header ?? "",
    defaults: Object.fromEntries(Object.entries(saved.settings ?? {}).map(([name, value]) => [name, String(value)])),
    recorder: !!saved.recorder_upstream, upstream: saved.recorder_upstream ?? EMPTY_SETUP.upstream, telemetry: saved.telemetry_wait !== undefined
  };
}
