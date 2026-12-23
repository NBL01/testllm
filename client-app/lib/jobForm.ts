import { getActiveLocale, translate, type Locale } from "./i18n";
import type { JobOptionsResponse } from "./types";

export const MAX_OUTPUT_TOKENS = 32768;
export const MAX_TIMEOUT_SECONDS = 3600;

export function validateJobNumbers(state: {
  repeat_count: number; temperature: number; max_output_tokens: number; timeout_seconds: number; limit: number;
}, locale: Locale = getActiveLocale()): string[] {
  const errors: string[] = [];
  if (!Number.isSafeInteger(state.repeat_count) || state.repeat_count < 1 || state.repeat_count > 100) errors.push(translate(locale, "validation.repeatCount"));
  if (!Number.isFinite(state.temperature) || state.temperature < 0) errors.push(translate(locale, "validation.temperature"));
  if (!Number.isInteger(state.max_output_tokens) || state.max_output_tokens < 1 || state.max_output_tokens > MAX_OUTPUT_TOKENS) errors.push(translate(locale, "validation.maxOutputTokens"));
  if (!Number.isFinite(state.timeout_seconds) || state.timeout_seconds < 5 || state.timeout_seconds > MAX_TIMEOUT_SECONDS) errors.push(translate(locale, "validation.timeoutSeconds"));
  if (!Number.isSafeInteger(state.limit) || state.limit < 0) errors.push(translate(locale, "validation.limit"));
  return errors;
}

export function validateJobOptions(value: JobOptionsResponse, locale: Locale = getActiveLocale()): JobOptionsResponse {
  const strings = (items: unknown): items is string[] => Array.isArray(items) && items.every(item => typeof item === "string" && item.trim());
  if (!value || !strings(value.providers) || !value.providers.length || !value.models_by_provider ||
      !value.providers.every(provider => strings(value.models_by_provider[provider])) ||
      !strings(value.evaluation_modes) || !value.evaluation_modes.length ||
      !strings(value.oracle_profiles) || value.oracle_profiles.length !== 1 || value.oracle_profiles[0] !== "default" ||
      !Array.isArray(value.datasets) || !value.datasets.every(dataset => dataset &&
        strings([dataset.id, dataset.label, dataset.input_path, dataset.evaluation_mode]) &&
        value.evaluation_modes.includes(dataset.evaluation_mode) &&
        (dataset.dataset_version === null || typeof dataset.dataset_version === "string")) ||
      new Set(value.datasets.map(dataset => dataset.id)).size !== value.datasets.length) {
    throw new Error(translate(locale, "validation.optionsCatalog"));
  }
  return value;
}
