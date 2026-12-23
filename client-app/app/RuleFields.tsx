"use client";

import type { TranslationKey } from "@/lib/i18n";
import { useLocale } from "@/app/LocaleProvider";

/** `options` stays text while it is typed. */
export type Rule = { oracle_type: string; expected_answer: string; options: string };

const HELP: Record<string, TranslationKey> = {
  exact_match: "rule.help.exact", keyword_match: "rule.help.keyword", numeric_tolerance: "rule.help.numeric",
  regex_match: "rule.help.regex", json_schema: "rule.help.json", word_overlap: "rule.help.overlap",
  semantic_match: "rule.help.overlap", semantic_similarity: "rule.help.overlap",
  composite_rule: "rule.help.composite", custom: "rule.help.composite"
};

export function ruleOf(row?: Record<string, unknown>): Rule {
  return { oracle_type: String(row?.oracle_type ?? ""), expected_answer: String(row?.expected_answer ?? ""),
    options: JSON.stringify(row?.metadata ?? {}, null, 2) };
}

/** The rule as the API takes it; null while the options are not a JSON object. */
export function ruleBody({ oracle_type, expected_answer, options }: Rule) {
  let metadata: unknown;
  try { metadata = JSON.parse(options.trim() || "{}"); } catch { return null; }
  return metadata && typeof metadata === "object" && !Array.isArray(metadata) ? { oracle_type, expected_answer, metadata: metadata as Record<string, unknown> } : null;
}

export function RuleFields({ rule, oracleTypes, onChange }: { rule: Rule; oracleTypes: string[]; onChange: (change: Partial<Rule>) => void }) {
  const { t } = useLocale();
  const help = HELP[rule.oracle_type];
  return <>
    <label>{t("rule.type")}
      <select value={rule.oracle_type} onChange={event => onChange({ oracle_type: event.target.value })}>
        {[...new Set([rule.oracle_type, ...oracleTypes])].map(type => <option key={type} value={type}>{type}</option>)}
      </select>
      {help && <span className="meta">{t(help)}</span>}
    </label>
    <label>{t("detail.expectedAnswer")}<textarea rows={4} value={rule.expected_answer} onChange={event => onChange({ expected_answer: event.target.value })} /></label>
    <label className="wide">{t("rule.options")}<textarea rows={Math.min(8, rule.options.split("\n").length + 1)} spellCheck={false} value={rule.options}
      onChange={event => onChange({ options: event.target.value })} /></label>
  </>;
}
