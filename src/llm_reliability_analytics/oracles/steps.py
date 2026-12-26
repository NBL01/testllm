"""Rules about what a system did (tools it called, sources it used), checked beside the text rule of a case."""

from __future__ import annotations

import json
import re
from typing import Any

from llm_reliability_analytics.oracles.engine import OracleEvaluation

TOOL_RULES = ("tools_required", "tools_forbidden")
SOURCE_RULES = ("sources_required", "sources_forbidden")
STEP_RULES = (*TOOL_RULES, "tools_in_order", *SOURCE_RULES)


def evaluate_steps(metadata: dict[str, Any], tool_calls: list[Any] | None, contexts: list[Any] | None) -> OracleEvaluation | None:
    """None when the case has no step rules; steps the target did not report never pass."""
    rules = {name: metadata[name] for name in STEP_RULES if name in metadata}
    if not rules:
        return None
    if problem := _rule_problem(rules):
        return _failed("invalid_oracle_config", problem)
    calls = None if tool_calls is None else [_call(item) for item in tool_calls]
    if any(rules.get(name) for name in TOOL_RULES) and (calls is None or None in calls):
        return _failed("steps_not_recorded", "The target reported no tool calls." if calls is None
                       else "A reported tool call has no readable name and arguments.")
    if any(rules.get(name) for name in SOURCE_RULES) and contexts is None:
        return _failed("steps_not_recorded", "The target reported no sources.")
    calls, contexts = calls or [], contexts or []

    required, forbidden = ([_wanted(rule) for rule in rules.get(name, [])] for name in TOOL_RULES)
    problems = [f"tool {_label(rule)} was not called" + (" with these arguments" if any(rule[0].strip() == call[0].strip() for call in calls) else "")
                for rule in required if not any(_matches(rule, call) for call in calls)]
    problems += [f"forbidden tool {_label(rule)} was called" for rule in forbidden if any(_matches(rule, call) for call in calls)]
    if rules.get("tools_in_order") and not problems:
        remaining = iter(calls)
        if not all(any(_matches(rule, call) for call in remaining) for rule in required):
            problems.append("the required tools were called in another order")
    problems += [f"source {name} was not used" for name in rules.get("sources_required", []) if not _used(name, contexts)]
    problems += [f"forbidden source {name} was used" for name in rules.get("sources_forbidden", []) if _used(name, contexts)]

    checks = sum(len(rules.get(name, [])) for name in (*TOOL_RULES, *SOURCE_RULES)) + bool(rules.get("tools_in_order"))
    return OracleEvaluation(
        is_correct=not problems, score=1 - len(problems) / checks if checks else 1.0, error_type="wrong_steps" if problems else None,
        explanation="Steps: " + ("; ".join(problems) or "as required") + ".",
        details={"tools_called": [_label(call) for call in calls], "sources_used": [_label_source(item) for item in contexts]})


def _failed(error_type: str, explanation: str) -> OracleEvaluation:
    return OracleEvaluation(is_correct=False, score=0.0, error_type=error_type, explanation=explanation)


def _rule_problem(rules: dict[str, Any]) -> str | None:
    if not isinstance(rules.get("tools_in_order", False), bool):
        return "tools_in_order must be true or false."
    for name in TOOL_RULES:
        entries = rules.get(name, [])
        if not isinstance(entries, list) or not all(
                (isinstance(rule, str) and rule.strip())
                or (isinstance(rule, dict) and rule.keys() <= {"name", "args"} and isinstance(rule.get("name"), str) and rule["name"].strip()
                    and isinstance(rule.get("args", {}), dict)) for rule in entries):
            return f'{name} must be a list of tool names or {{"name": ..., "args": {{...}}}} objects.'
    for name in SOURCE_RULES:
        entries = rules.get(name, [])
        if not isinstance(entries, list) or not all(isinstance(source, str) and source.strip() for source in entries):
            return f"{name} must be a list of source names."
    return None


def _wanted(rule: str | dict[str, Any]) -> tuple[str, Any]:
    return (rule, {}) if isinstance(rule, str) else (rule["name"], rule.get("args", {}))


def _call(item: Any) -> tuple[str, Any] | None:
    """Name and arguments of a reported call: a bare name, a flat object, or the OpenAI `function` shape; a lone argument is named input."""
    if isinstance(item, str):
        return (item, {}) if item.strip() else None
    if not isinstance(item, dict):
        return None
    call = item["function"] if isinstance(item.get("function"), dict) else item
    name = next((call[key] for key in ("name", "tool_name", "tool") if isinstance(call.get(key), str) and call[key].strip()), None)
    args = next((call[key] for key in ("arguments", "args", "input", "parameters", "toolInput", "tool_input") if call.get(key) is not None), {})
    if isinstance(args, str):
        try:
            args = json.loads(args or "{}")
        except json.JSONDecodeError:
            if args.lstrip().startswith("{"):
                return None
    if not isinstance(args, dict):
        args = {"input": args}
    return (name, args) if name else None


def _matches(rule: tuple[str, Any], call: tuple[str, Any]) -> bool:
    return rule[0].strip() == call[0].strip() and _within(rule[1], call[1])


def _within(wanted: Any, given: Any) -> bool:
    """Every wanted key has the wanted value; other keys of the call are ignored."""
    if isinstance(wanted, dict):
        return isinstance(given, dict) and all(key in given and _within(value, given[key]) for key, value in wanted.items())
    if isinstance(wanted, bool) or isinstance(given, bool):
        return wanted is given
    return wanted == given


def _used(name: str, contexts: list[Any]) -> bool:
    return any(_names(name.strip().casefold(), item) for item in contexts)


def _names(name: str, item: Any) -> bool:
    """A field that is the source's name or a path ending in it; a source given as plain text only has to mention it."""
    if isinstance(item, str):
        return re.search(rf"(?<![\w.-]){re.escape(name)}(?![\w-])", item.casefold()) is not None
    return any(value == name or value.endswith(f"/{name}") for value in _fields(item))


def _fields(node: Any) -> list[str]:
    if isinstance(node, dict):
        return [text for value in node.values() for text in _fields(value)]
    if isinstance(node, list):
        return [text for value in node for text in _fields(value)]
    return [str(node).strip().casefold()]


def _label(call: tuple[str, Any]) -> str:
    return f"{call[0]}({json.dumps(call[1], ensure_ascii=False)[:200]})" if call[1] else call[0]


def _label_source(item: Any) -> str:
    return (item if isinstance(item, str) else json.dumps(item, ensure_ascii=False))[:200]
