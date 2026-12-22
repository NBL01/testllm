"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useMemo, useRef, useState } from "react";
import { checkTarget, createJob, getHealth, getJobOptions, getModels, runJob } from "@/lib/api";
import { API_BASE_URL, ApiClientError } from "@/lib/apiClient";
import type { JobOptionsResponse, ModelsResponse, TargetCheckResult } from "@/lib/types";
import { validateJobNumbers } from "@/lib/jobForm";
import { formatMs, formatTarget, jobHref } from "@/lib/format";
import { useLocale, type LocaleContextValue } from "@/app/LocaleProvider";
import { Notice, PageHeader } from "@/app/ui";

type Provider = "mock" | "ollama" | "local" | "openai_compatible";
type EvaluationMode = "regression" | "exploratory" | "adversarial" | "trace_replay";

type JobFormState = {
  input_path: string;
  provider: Provider;
  model_name: string;
  model_version: string;
  dataset_version: string;
  evaluation_mode: EvaluationMode;
  oracle_profile: string;
  repeat_count: number;
  temperature: number;
  max_output_tokens: number;
  timeout_seconds: number;
  limit: number;
  notes: string;
};

type StatusFlag = "checking" | "ok" | "down" | "not_checked";

type StatusPanelState = {
  backend: StatusFlag;
  ollama: StatusFlag;
  installedModelCount: number | null;
  modelsEndpointAvailable: boolean;
};

type UiError = {
  title: string;
  likelyCause: string;
  technicalDetail: string;
  suggestedCommand?: string;
};

const defaultState: JobFormState = {
  input_path: "",
  provider: "mock",
  model_name: "mock-baseline",
  model_version: "",
  dataset_version: "",
  evaluation_mode: "regression",
  oracle_profile: "default",
  repeat_count: 3,
  temperature: 0,
  max_output_tokens: 128,
  timeout_seconds: 30,
  limit: 0,
  notes: ""
};

const defaultStatus: StatusPanelState = {
  backend: "checking",
  ollama: "not_checked",
  installedModelCount: null,
  modelsEndpointAvailable: false
};

function dedupe(values: string[]): string[] {
  const seen = new Set<string>();
  const output: string[] = [];
  for (const value of values) {
    const normalized = value.trim();
    if (!normalized || seen.has(normalized)) continue;
    seen.add(normalized);
    output.push(normalized);
  }
  return output;
}

function toUiError(error: unknown, t: LocaleContextValue["t"]): UiError {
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

type TargetCheck = { targetId: string; result?: TargetCheckResult; error?: UiError };

function CheckOutcome({ check, locale, t }: { check: TargetCheck; locale: LocaleContextValue["locale"]; t: LocaleContextValue["t"] }) {
  const { result, error } = check;
  if (error) return <Notice tone="error" title={error.title} role="alert"><p className="meta"><code>{error.technicalDetail}</code></p></Notice>;
  if (!result) return <p className="meta" role="status">{t("newJob.testing")}</p>;
  const parts = [["newJob.checkOutput", result.output], ["newJob.checkContexts", result.contexts], ["newJob.checkToolCalls", result.tool_calls]] as const;
  return (
    <Notice tone={result.ok ? "success" : "error"} title={t(result.ok ? "newJob.checkOk" : "newJob.checkFailed")} role="status">
      <p className="meta">{t("newJob.checkLatency", { latency: formatMs(result.latency_ms, locale) })}</p>
      {result.error && <p className="error">{result.error_type}: {result.error}</p>}
      {parts.map(([label, value]) => value !== null && <div key={label}>
        <strong>{t(label)}</strong>
        <pre>{typeof value === "string" ? value : JSON.stringify(value, null, 2)}</pre>
      </div>)}
      {result.raw !== null && <details><summary>{t("newJob.checkRaw")}</summary><pre>{result.raw}</pre></details>}
    </Notice>
  );
}

export default function NewJobPage() {
  const { locale, t } = useLocale();
  const router = useRouter();
  const [state, setState] = useState<JobFormState>(defaultState);
  const [datasetPreset, setDatasetPreset] = useState("");
  const [datasetSource, setDatasetSource] = useState<"preset" | "custom">("preset");
  const [discoveryAttempt, setDiscoveryAttempt] = useState(0);
  const submitLock = useRef(false);
  const [options, setOptions] = useState<JobOptionsResponse | null>(null);
  const [modelsSnapshot, setModelsSnapshot] = useState<ModelsResponse | null>(null);
  const [statusPanel, setStatusPanel] = useState<StatusPanelState>(defaultStatus);
  const [submitMode, setSubmitMode] = useState<"idle" | "draft" | "run">("idle");
  const submitting = submitMode !== "idle";
  const [loadingOptions, setLoadingOptions] = useState(true);
  const [apiError, setApiError] = useState<UiError | null>(null);
  const [successJobId, setSuccessJobId] = useState<string>("");
  const [targetId, setTargetId] = useState("");
  const [targetCheck, setTargetCheck] = useState<TargetCheck | null>(null);
  const checkSequence = useRef(0);
  const targets = options?.targets ?? [];
  const configMode = targets.length > 0;
  const selectedDataset = options?.datasets.find(dataset => dataset.id === datasetPreset);
  const effectiveDataset = datasetSource === "preset" ? selectedDataset : {
    input_path: state.input_path.trim(), dataset_version: state.dataset_version.trim() || null,
    evaluation_mode: state.evaluation_mode
  };

  const modelChoices = useMemo(() => {
    const providerOptions = options?.models_by_provider[state.provider] || [];
    if (state.provider === "mock") {
      return dedupe(providerOptions);
    }
    return dedupe([
      ...(modelsSnapshot?.available_models || []),
      ...providerOptions
    ]);
  }, [modelsSnapshot?.available_models, options?.models_by_provider, state.provider]);

  // OpenAI-compatible endpoints serve arbitrary model names; local Ollama names are only suggestions.
  const freeTextModel = state.provider === "openai_compatible";

  const selectedModelMayBeMissing = useMemo(() => {
    if (state.provider !== "ollama" && state.provider !== "local") return false;
    if (!statusPanel.modelsEndpointAvailable || !modelsSnapshot) return false;
    if (!modelsSnapshot.ollama_reachable) return true;
    if (!state.model_name.trim()) return true;
    return !modelsSnapshot.installed_models.includes(state.model_name.trim());
  }, [state.provider, state.model_name, statusPanel.modelsEndpointAvailable, modelsSnapshot]);

  const validationErrors = (() => {
    const errors = validateJobNumbers(state, locale);
    if (!configMode && !state.provider.trim()) errors.push(t("validation.providerRequired"));
    if (!configMode && !state.model_name.trim()) errors.push(t("validation.modelRequired"));
    if (!effectiveDataset?.input_path.trim()) errors.push(t("validation.datasetRequired"));
    if (effectiveDataset?.input_path && !/\.(jsonl|csv)$/i.test(effectiveDataset.input_path)) errors.push(t("validation.datasetExt"));
    if (!configMode && options && !options.providers.includes(state.provider)) errors.push(t("validation.providerUnsupported"));
    if (!configMode && !freeTextModel && !modelChoices.includes(state.model_name)) errors.push(t("validation.modelCatalog"));
    return errors;
  })();

  const formInvalid = validationErrors.length > 0;

  useEffect(() => {
    let active = true;
    async function loadOptions() {
      setLoadingOptions(true);
      setApiError(null);
      try {
        const loaded = await getJobOptions();
        if (!active) return;
        setOptions(loaded);
        const first = loaded.targets?.[0];
        setTargetId(previous => loaded.targets?.some(item => item.id === previous) ? previous : first?.id ?? "");
        if (first && loaded.defaults) {
          const defaults = loaded.defaults;
          const keys = ["temperature", "max_output_tokens", "repeat_count", "timeout_seconds"] as const;
          // Only fields the user has not edited yet take the config default.
          setState(previous => ({ ...previous, ...Object.fromEntries(keys.filter(key => previous[key] === defaultState[key]).map(key => [key, defaults[key]])) }));
        }
        setDatasetPreset(previous => previous || loaded.datasets[0]?.id || "");
      } catch (error) {
        if (active) setApiError(toUiError(error, t));
      } finally {
        if (active) setLoadingOptions(false);
      }
    }
    void loadOptions();
    return () => { active = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [discoveryAttempt, locale]);

  useEffect(() => {
    let active = true;
    setStatusPanel(defaultStatus);
    async function loadStatus() {
      try {
        const health = await getHealth();
        if (!active) return;
        setStatusPanel((prev) => ({
          ...prev,
          backend: health.status === "ok" ? "ok" : "down"
        }));
      } catch {
        if (!active) return;
        setStatusPanel((prev) => ({ ...prev, backend: "down" }));
      }

      try {
        const models = await getModels();
        if (!active) return;
        setModelsSnapshot(models);
        setStatusPanel((prev) => ({
          ...prev,
          modelsEndpointAvailable: true,
          ollama: models.ollama_reachable ? "ok" : "down",
          installedModelCount: models.installed_models.length
        }));
      } catch (error) {
        if (!active) return;
        setModelsSnapshot(null);
        if (error instanceof ApiClientError && error.status === 404) {
          setStatusPanel((prev) => ({
            ...prev,
            modelsEndpointAvailable: false,
            ollama: "not_checked",
            installedModelCount: null
          }));
          return;
        }
        setStatusPanel((prev) => ({
          ...prev,
          modelsEndpointAvailable: false,
          ollama: prev.backend === "down" ? "not_checked" : "down",
          installedModelCount: null
        }));
      }
    }
    void loadStatus();
    return () => { active = false; };
  }, [discoveryAttempt]);

  useEffect(() => {
    setState((prev) => {
      const providerModels = modelChoices;
      const modelName = prev.provider === "openai_compatible" ? (prev.model_name.startsWith("mock-") ? "" : prev.model_name)
        : providerModels.includes(prev.model_name) ? prev.model_name : (providerModels[0] || "");
      return { ...prev, model_name: modelName };
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [state.provider, modelChoices.join("|")]);

  function selectTarget(nextTarget: string) {
    checkSequence.current += 1;
    setTargetId(nextTarget);
    setTargetCheck(null);
  }

  async function testConnection() {
    const sequence = ++checkSequence.current;
    const checked = targetId;
    setTargetCheck({ targetId: checked });
    let outcome: TargetCheck;
    try {
      outcome = { targetId: checked, result: await checkTarget(checked) };
    } catch (error) {
      outcome = { targetId: checked, error: toUiError(error, t) };
    }
    if (checkSequence.current === sequence) setTargetCheck(outcome);
  }

  const shownCheck = targetCheck?.targetId === targetId ? targetCheck : null;
  const checking = !!shownCheck && !shownCheck.result && !shownCheck.error;

  function applyDatasetPreset(nextPreset: string) {
    setDatasetPreset(nextPreset);
    setDatasetSource("preset");
    setState((prev) => ({
      ...prev,
      input_path: "", dataset_version: "", evaluation_mode: "regression"
    }));
  }

  async function submitJob(startImmediately: boolean) {
    if (formInvalid || submitLock.current || !options || loadingOptions || !effectiveDataset) return;
    submitLock.current = true;
    setSubmitMode(startImmediately ? "run" : "draft");
    setApiError(null);
    setSuccessJobId("");

    let createdJobId = "";
    try {
      const payload: Record<string, unknown> = {
        ...state,
        input_path: effectiveDataset.input_path,
        dataset_version: effectiveDataset.dataset_version,
        evaluation_mode: effectiveDataset.evaluation_mode,
        model_name: state.model_name.trim(),
        model_version: state.model_version.trim(),
        oracle_profile: "default",
        limit: state.limit > 0 ? state.limit : null
      };
      if (configMode) {
        delete payload.provider;
        delete payload.model_name;
        payload.target_id = targetId;
      }
      const job = await createJob(payload);
      createdJobId = job.job_id;
      setSuccessJobId(job.job_id);
      if (startImmediately) {
        await runJob(job.job_id);
        router.push(jobHref(job.job_id));
      }
    } catch (error) {
      if (!createdJobId) submitLock.current = false;
      setApiError(toUiError(error, t));
    } finally {
      setSubmitMode("idle");
    }
  }

  function onSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void submitJob(false);
  }

  const providerLabel = (provider: string) =>
    provider === "openai_compatible" ? t("newJob.providerOpenAiCompatible") : provider;

  return (
    <main className="page">
      <PageHeader title={t("newJob.title")} subtitle={t("newJob.subtitle")}>
        <Link className="btn btn-secondary" href="/jobs">{t("newJob.backToJobs")}</Link>
      </PageHeader>

      <section className="panel">
        {statusPanel.backend === "down" ? <p className="meta">API: <code>{API_BASE_URL}</code>. {t("newJob.apiDownHintBefore")} <code>NEXT_PUBLIC_API_BASE_URL</code> {t("newJob.apiDownHintIn")}
          <code> client-app/.env.local</code>{t("newJob.apiDownHintMiddle")}
          <code> .venv/bin/python -m uvicorn llm_reliability_analytics.main:app --app-dir src --reload</code>.</p>
          : API_BASE_URL && <p className="meta">API: <code>{API_BASE_URL}</code></p>}
        <div className="status-line" aria-live="polite">
          <h2>{t("newJob.systemStatus")}</h2>
          <div className="status-item">
            <strong>{t("newJob.backendApi")}</strong>
            <div className="meta">
              {statusPanel.backend === "checking" && t("newJob.flag.checking")}
              {statusPanel.backend === "ok" && t("newJob.flag.ok")}
              {statusPanel.backend === "down" && t("newJob.flag.unreachable")}
            </div>
          </div>
          <div className="status-item">
            <strong>{t("newJob.ollamaStatus")}</strong>
            <div className="meta">
              {statusPanel.ollama === "ok" && t("newJob.flag.reachable")}
              {statusPanel.ollama === "down" && t("newJob.flag.unreachable")}
              {statusPanel.ollama === "not_checked" && t("newJob.flag.notChecked")}
              {statusPanel.ollama === "checking" && t("newJob.flag.checking")}
            </div>
          </div>
          <div className="status-item">
            <strong>{t("newJob.installedModelCount")}</strong>
            <div className="meta">
              {statusPanel.installedModelCount === null ? t("newJob.flag.notChecked") : String(statusPanel.installedModelCount)}
            </div>
          </div>
          <button className="btn btn-secondary" type="button" disabled={loadingOptions || submitting || !!successJobId}
            onClick={() => setDiscoveryAttempt(value => value + 1)}>{t("newJob.recheckStatus")}</button>
        </div>
      </section>

      <form className="panel grid" onSubmit={onSubmit}>
        {loadingOptions && <p className="meta">{t("newJob.loadingOptions")}</p>}
        <fieldset className="grid form-fields" disabled={submitting || !!successJobId}>
        <section className="form-section">
          <h2>{t("newJob.section.target")}</h2>
          <div className="grid">
          <div className="form-grid">
            {configMode ? <div>
              <label>
                {t("newJob.target")}
                <select value={targetId} onChange={event => selectTarget(event.target.value)}>
                  {targets.map(target => (
                    <option key={target.id} value={target.id}>{formatTarget(target)}</option>
                  ))}
                </select>
              </label>
              <div className="btn-row">
                <button className="btn btn-secondary" type="button" disabled={checking} onClick={() => void testConnection()}>{t("newJob.testConnection")}</button>
              </div>
            </div> : <><label>
              {t("newJob.provider")}
              <select
                value={state.provider}
                onChange={(event) => {
                  const provider = event.target.value as Provider;
                  setState((prev) => ({ ...prev, provider }));
                }}
              >
                {(options?.providers || ["mock", "ollama", "local"]).map((provider) => (
                  <option key={provider} value={provider}>
                    {providerLabel(provider)}
                  </option>
                ))}
              </select>
            </label>
            <label>
              {t("newJob.modelName")}
              {freeTextModel ? <>
                <input className="input" list="model-suggestions" placeholder={t("newJob.modelPlaceholder")} value={state.model_name}
                  onChange={(event) => setState((prev) => ({ ...prev, model_name: event.target.value }))} />
                <datalist id="model-suggestions">{modelChoices.map(model => <option key={model} value={model} />)}</datalist>
              </> : <select
                value={state.model_name}
                onChange={(event) => setState((prev) => ({ ...prev, model_name: event.target.value }))}
              >
                {modelChoices.map((model) => (
                  <option key={model} value={model}>
                    {model}
                  </option>
                ))}
              </select>}
            </label></>}
            <label>
              {t("newJob.modelVersion")}
              <input className="input" placeholder="0.01" value={state.model_version}
                onChange={(event) => setState((prev) => ({ ...prev, model_version: event.target.value }))} />
              <span className="meta">{t("newJob.modelVersionHint")}</span>
            </label>
            <label>
              {t("newJob.evaluationMode")}
              <select
                value={effectiveDataset?.evaluation_mode || state.evaluation_mode}
                disabled={datasetSource === "preset"}
                onChange={(event) =>
                  setState((prev) => ({
                    ...prev,
                    evaluation_mode: event.target.value as EvaluationMode
                  }))
                }
              >
                {(options?.evaluation_modes || ["regression", "exploratory", "adversarial", "trace_replay"]).map(
                  (mode) => (
                    <option key={mode} value={mode}>
                      {mode}
                    </option>
                  )
                )}
              </select>
            </label>
          </div>
          {configMode && shownCheck && <CheckOutcome check={shownCheck} locale={locale} t={t} />}
          {!configMode && freeTextModel && <p className="meta">
            {t("newJob.openAiHintBefore")} <code>{options?.openai_compatible_base_url ?? t("newJob.openAiHintFallback")}</code>{t("newJob.openAiHintMiddle")}{" "}
            <code>LLM_RELIABILITY_OPENAI_BASE_URL</code> {t("newJob.openAiHintAnd")} <code>LLM_RELIABILITY_OPENAI_API_KEY</code>{t("newJob.openAiHintEnd")}
          </p>}
          {!configMode && selectedModelMayBeMissing && (
            <p className="error" role="alert">
              {t("newJob.ollamaMissingBefore")} <code>ollama pull {state.model_name}</code>.
            </p>
          )}
          </div>
        </section>

        <section className="form-section">
          <h2>{t("newJob.section.dataset")}</h2>
          <div className="grid">
          <div className="form-grid">
            <label>
              {t("newJob.datasetSource")}
              <select value={datasetSource} onChange={event => {
                setDatasetSource(event.target.value as "preset" | "custom");
                setState(prev => ({ ...prev, input_path: "", dataset_version: "", evaluation_mode: "regression" }));
              }}>
                <option value="preset">{t("newJob.datasetSourcePreset")}</option>
                <option value="custom">{t("newJob.datasetSourceCustom")}</option>
              </select>
            </label>
            {datasetSource === "preset" && <label>
              {t("newJob.datasetPreset")}
              <select value={datasetPreset} onChange={(event) => applyDatasetPreset(event.target.value)}>
                <option value="" disabled>{t("newJob.selectDataset")}</option>
                {(options?.datasets || []).map(dataset => (
                  <option key={dataset.id} value={dataset.id}>
                    {dataset.label}
                  </option>
                ))}
              </select>
            </label>}
            <label>
              {t("newJob.oracleProfile")}
              <select
                value="default"
                disabled
              >
                {(options?.oracle_profiles || ["default"]).map((profile) => (
                  <option key={profile} value={profile}>
                    {profile}
                  </option>
                ))}
              </select>
            </label>
            <label>
              {t("newJob.datasetVersion")}
              <input
                className="input"
                value={effectiveDataset?.dataset_version || ""}
                disabled={datasetSource === "preset"}
                onChange={(event) => setState((prev) => ({ ...prev, dataset_version: event.target.value }))}
              />
            </label>
          </div>
          <p className="meta">{t("newJob.oracleHint")}</p>
          {datasetSource === "custom" && (
            <label>
              {t("newJob.customDatasetPath")}
              <input
                className="input"
                placeholder="data/raw/my_test_cases.jsonl"
                value={state.input_path}
                onChange={(event) => setState(prev => ({ ...prev, input_path: event.target.value }))}
              />
            </label>
          )}
          <p className="meta" aria-live="polite">{t("newJob.effectiveDataset")} <code>{effectiveDataset?.input_path || t("common.notSelected")}</code>
            {" | "}{t("newJob.versionLabel")} {effectiveDataset?.dataset_version || t("common.datasetDefined")}{" | "}{t("newJob.modeLabel")} {effectiveDataset?.evaluation_mode || t("common.notSelected")}.{" "}
            {t("newJob.customPathHint")}</p>
          </div>
        </section>

        <section className="form-section">
          <h2>{t("newJob.section.runSettings")}</h2>
          <div className="grid">
          <div className="form-grid">
            <label>
              {t("newJob.repeatCount")}
              <input
                className="input"
                type="number"
                min={1}
                step={1}
                value={Number.isFinite(state.repeat_count) ? state.repeat_count : ""}
                onChange={(event) => setState((prev) => ({ ...prev, repeat_count: event.target.valueAsNumber }))}
              />
            </label>
            <label>
              {t("newJob.temperature")}
              <input
                className="input"
                type="number"
                min={0}
                step="any"
                value={Number.isFinite(state.temperature) ? state.temperature : ""}
                onChange={(event) => setState((prev) => ({ ...prev, temperature: event.target.valueAsNumber }))}
              />
            </label>
            <label>
              {t("newJob.maxOutputTokens")}
              <input
                className="input"
                type="number"
                min={1}
                max={1024}
                step={1}
                value={Number.isFinite(state.max_output_tokens) ? state.max_output_tokens : ""}
                onChange={(event) => setState((prev) => ({ ...prev, max_output_tokens: event.target.valueAsNumber }))}
              />
            </label>
            <label>
              {t("newJob.timeoutSeconds")}
              <input
                className="input"
                type="number"
                min={5}
                max={300}
                step="any"
                value={Number.isFinite(state.timeout_seconds) ? state.timeout_seconds : ""}
                onChange={(event) => setState((prev) => ({ ...prev, timeout_seconds: event.target.valueAsNumber }))}
              />
            </label>
            <label>
              {t("newJob.limit")}
              <input
                className="input"
                type="number"
                min={0}
                step={1}
                value={Number.isFinite(state.limit) ? state.limit : ""}
                onChange={(event) => setState((prev) => ({ ...prev, limit: event.target.valueAsNumber }))}
              />
            </label>
          </div>
          <p className="meta">
            <code>pass^k</code> {t("newJob.passKHintBefore")} <code>temperature = 0</code>{t("newJob.passKHintMiddle")} <code>0.2–0.7</code>{t("newJob.passKHintEnd")}
          </p>
          </div>
        </section>

        <label>
          {t("newJob.notes")}
          <textarea
            rows={4}
            value={state.notes}
            onChange={(event) => setState((prev) => ({ ...prev, notes: event.target.value }))}
          />
        </label>
        </fieldset>

        {validationErrors.length > 0 && (
          <Notice tone="error" title={t("newJob.formValidation")} aria-live="polite">
            {validationErrors.map((item) => <p className="error" key={item}>{item}</p>)}
          </Notice>
        )}

        {apiError && (
          <Notice tone="error" title={apiError.title} role="alert">
            <p className="meta">{t("newJob.likelyCause")} {apiError.likelyCause}</p>
            <p className="meta">{t("newJob.technicalDetail")} <code>{apiError.technicalDetail}</code></p>
            {apiError.suggestedCommand && <p className="meta">{t("newJob.suggestedCommand")} <code>{apiError.suggestedCommand}</code></p>}
          </Notice>
        )}

        {successJobId && (
          <Notice tone="success" title={t("newJob.draftCreatedTitle")} role="status">
            <p className="meta">job_id: <code>{successJobId}</code></p>
            <div className="btn-row">
              <Link className="btn btn-primary" href={jobHref(successJobId)}>{t("newJob.viewJob")}</Link>
            </div>
          </Notice>
        )}

        <div className="btn-row">
          <button
            className="btn btn-primary"
            disabled={submitting || !!successJobId || formInvalid || loadingOptions || !options}
            onClick={() => void submitJob(true)}
            type="button"
          >
            {submitMode === "run" ? t("newJob.creatingAndStarting") : t("newJob.createAndRun")}
          </button>
          <button
            className="btn btn-secondary"
            disabled={submitting || !!successJobId || formInvalid || loadingOptions || !options}
            type="submit"
          >
            {successJobId ? t("newJob.draftCreatedBtn") : submitMode === "draft" ? t("newJob.creatingBtn") : t("newJob.createDraftBtn")}
          </button>
        </div>
      </form>
    </main>
  );
}
