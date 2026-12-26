"""Run configuration (`llmrel.yaml`) and the job parameter bounds it shares with the evaluation-job API."""

from __future__ import annotations

import json
import math
import os
import re
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, PrivateAttr, ValidationInfo, field_validator, model_validator

Provider = Literal["mock", "ollama", "local", "openai_compatible", "http", "python"]
Temperature = Annotated[float, Field(ge=0)]
MaxOutputTokens = Annotated[int, Field(ge=1, le=32_768)]  # models that reason first need thousands
TimeoutSeconds = Annotated[float, Field(ge=5.0, le=3600.0)]
RepeatCount = Annotated[int, Field(ge=1, le=100)]  # each repeat multiplies every case
Seed = Annotated[int, Field(ge=0, le=2**31 - 1)]
TopP = Annotated[float, Field(gt=0, le=1)]

Slug = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")]
EnvName = Annotated[str, Field(pattern=r"^[A-Z_][A-Z0-9_]*$")]
HeaderName = Annotated[str, Field(pattern=r"^[A-Za-z0-9!#$%&'*+.^_`|~-]+$")]


def _plain_value(value: Any) -> Any:
    if not isinstance(value, str | bool | int | float) or (isinstance(value, float) and not math.isfinite(value)):
        raise ValueError("must be text, a number, or true or false")
    return value


SettingValue = Annotated[bool | int | float | Annotated[str, Field(max_length=100_000)], BeforeValidator(_plain_value)]
Settings = dict[Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")], SettingValue]
SYSTEM_PROMPT = "system_prompt"
MODEL_SERVERS = {"ollama", "local", "openai_compatible"}
CASE_SLOTS = {"prompt", "seed"}
RUN_SLOTS = {"session_id", "temperature", "max_tokens"}  # filled by the tester unless a setting has the same name
CHAT_FIELDS = {"model", "messages", "temperature", "max_tokens", "stream", "seed", "top_p"}

SAVED_KEY = "the key saved on the Connect page"
DEFAULT_MAX_TOKENS = 512
DEFAULT_TIMEOUT_SECONDS = 120.0

_PATH = re.compile(r"^\$$|^(?:\$\.)?(?:[^.\[\]$\s]+|\[(?:\d+|\*)\])(?:\.[^.\[\]$\s]+|\[(?:\d+|\*)\])*$")
_CREDENTIAL_HEADER = re.compile(r"authorization|cookie|api[-_]?key|token|secret|password", re.IGNORECASE)
_SLOT = re.compile(r"\{\{(.*?)\}\}")


class _Section(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False, hide_input_in_errors=True)


def _plain_http_url(value: str | None) -> str | None:
    if not isinstance(value, str):
        return value
    if "{{" in value:
        raise ValueError("must be a fixed address; slots work only in http.body")
    if any(ch in "?#" or ch <= " " or ch == "\x7f" for ch in value):
        raise ValueError("must be a plain URL without query, fragment or whitespace")
    try:
        parts = urlsplit(value)
        parts.port  # noqa: B018 - raises on a malformed port
    except ValueError as exc:
        raise ValueError("must be a valid http(s) URL") from exc
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise ValueError("must be an http(s) URL with a host")
    if parts.username is not None or parts.password is not None:
        raise ValueError("must not embed credentials; use api_key_env or http.auth")
    return value


class HttpAuth(_Section):
    type: Literal["bearer", "api_key", "basic"]
    token_env: EnvName | None = None
    header: HeaderName | None = None
    username_env: EnvName | None = None
    password_env: EnvName | None = None

    @model_validator(mode="after")
    def _fields_match_type(self) -> "HttpAuth":
        wanted = {"bearer": {"token_env"}, "api_key": {"token_env", "header"}, "basic": {"username_env", "password_env"}}[self.type]
        given = {name for name in ("token_env", "header", "username_env", "password_env") if getattr(self, name) is not None}
        if given != wanted:
            raise ValueError(f"type {self.type} takes exactly: {', '.join(sorted(wanted))}")
        return self


class HttpResponse(_Section):
    output: str
    contexts: str | None = None
    tool_calls: str | None = None
    missing_is_empty: bool = Field(default=False, description="Your API leaves contexts or tool_calls out when nothing was used; otherwise a missing one is unknown.")

    @field_validator("output", "contexts", "tool_calls")
    @classmethod
    def _path(cls, value: str | None) -> str | None:
        if value is not None and not _PATH.match(value):
            raise ValueError("must be a path of dotted keys, [index] and [*] for every item, for example data.items[0].text or messages[*].text")
        return value


def _json_only(value: dict[str, Any]) -> dict[str, Any]:
    try:
        json.dumps(value, allow_nan=False)
    except (TypeError, ValueError):
        raise ValueError("must hold only JSON values (quote dates and special numbers)") from None
    return value


def _strings(node: Any) -> list[str]:
    if isinstance(node, str):
        return [node]
    if isinstance(node, dict):
        return [text for value in node.values() for text in _strings(value)]
    if isinstance(node, list):
        return [text for value in node for text in _strings(value)]
    return []


def _slots(body: dict[str, Any]) -> set[str]:
    return {slot for text in _strings(body) for slot in _SLOT.findall(text)}


class HttpTarget(_Section):
    url: str
    method: Literal["POST", "PUT", "PATCH"] = "POST"
    headers: dict[HeaderName, str] = Field(default_factory=dict)
    body: dict[str, Any]
    response: HttpResponse
    auth: HttpAuth | None = None
    ca_bundle: str | None = None
    client_cert: str | None = None
    client_key: str | None = None
    validate_status: list[Annotated[int, Field(ge=100, le=599)]] | None = Field(default=None, min_length=1)

    @field_validator("url", mode="before")
    @classmethod
    def _plain_url(cls, value: str) -> str:
        return _plain_http_url(value)

    @field_validator("headers")
    @classmethod
    def _headers(cls, value: dict[str, str]) -> dict[str, str]:
        for name, text in value.items():
            if _CREDENTIAL_HEADER.search(name):
                raise ValueError(f"header {name} looks like a credential; put it in http.auth, by env-var name")
            if not (text.isascii() and text.isprintable()):
                raise ValueError(f"header {name} must hold printable ASCII")
        return value

    @field_validator("body")
    @classmethod
    def _body(cls, value: dict[str, Any]) -> dict[str, Any]:
        _json_only(value)
        if "prompt" not in _slots(value):
            raise ValueError("must contain a {{prompt}} slot in a string value")
        return value

    def setting_slots(self) -> set[str]:
        return _slots(self.body) - CASE_SLOTS

    @field_validator("ca_bundle", "client_cert", "client_key")
    @classmethod
    def _absolute(cls, value: str | None) -> str | None:
        if value is not None and not os.path.isabs(value):
            raise ValueError("must be an absolute path")
        return value

    @model_validator(mode="after")
    def _consistent(self) -> "HttpTarget":
        if self.client_key and not self.client_cert:
            raise ValueError("client_key needs client_cert")
        if self.auth and self.auth.header and self.auth.header.lower() in {name.lower() for name in self.headers}:
            raise ValueError(f"header {self.auth.header} is set by http.auth; remove it from headers")
        return self


class PythonTarget(_Section):
    callable: str = Field(pattern=r"^[A-Za-z_]\w*(\.[A-Za-z_]\w*)*:[A-Za-z_]\w*$", description="module:function")
    path: str = Field(default=".", min_length=1, description="Directory added to the import path; relative to the config file.")


class TargetConfig(_Section):
    id: Slug
    provider: Provider
    model: str = Field(min_length=1)
    model_version: str = ""
    base_url: str | None = None
    api_key_env: EnvName | None = None
    extra_body: dict[str, Any] | None = Field(
        default=None, description="More fields for the request to an openai_compatible server, for example chat_template_kwargs or params.")
    settings: Settings = Field(
        default_factory=dict, description="Values a job may change, with their defaults. They are saved with every job, so never put a key here. "
        "Model servers take system_prompt; http fills {{name}} slots in the body; a python function gets options['settings'].")
    http: HttpTarget | None = Field(default=None, validate_default=True)
    python: PythonTarget | None = Field(default=None, validate_default=True)
    recorder_upstream: str | None = Field(
        default=None, description="Address of the model server your system uses. Your system then calls <tester>/recorder/<target id> instead.")
    telemetry_wait: float | None = Field(
        default=None, gt=0, le=60,
        description="Seconds to wait after each answer for your system's OpenTelemetry export, sent to <tester>/telemetry/<target id>/v1/traces.")
    _saved_key: str = PrivateAttr(default="")  # private, so no dump, schema or error text ever holds it

    @field_validator("base_url", "api_key_env", "extra_body")
    @classmethod
    def _endpoint_only_for_openai_compatible(cls, value: Any, info: ValidationInfo) -> Any:
        if value is not None and info.data.get("provider", "openai_compatible") != "openai_compatible":
            raise ValueError(f"{info.field_name} is only valid for provider openai_compatible")
        return value

    @field_validator("extra_body")
    @classmethod
    def _extra_fields(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        if taken := CHAT_FIELDS & (value or {}).keys():
            raise ValueError(f"{', '.join(sorted(taken))} is sent by the tester itself")
        return value and _json_only(value)

    @field_validator("base_url")
    @classmethod
    def _base_only(cls, value: str | None) -> str | None:
        return value and re.sub(r"/chat/completions/?$", "", value)  # the client adds it

    @field_validator("settings")
    @classmethod
    def _settings_reach_the_target(cls, value: Settings, info: ValidationInfo) -> Settings:
        provider = info.data.get("provider")
        if provider == "mock" and value:
            raise ValueError("provider mock takes no settings")
        if provider in MODEL_SERVERS:
            resolve_settings({SYSTEM_PROMPT: ""}, value)
        if reserved := CASE_SLOTS & value.keys():
            raise ValueError(f"{', '.join(sorted(reserved))} comes from the test case; use another name")
        return value

    @field_validator("recorder_upstream", "telemetry_wait")
    @classmethod
    def _steps_only_for_systems(cls, value: str | float | None, info: ValidationInfo) -> str | float | None:
        if value is not None and info.data.get("provider", "http") not in {"http", "python"}:
            raise ValueError(f"{info.field_name} is only valid for providers http and python")
        return value

    @field_validator("base_url", "recorder_upstream", mode="before")
    @classmethod
    def _plain_url(cls, value: str | None) -> str | None:
        return _plain_http_url(value)

    @field_validator("http", "python")
    @classmethod
    def _block_matches_provider(cls, value: HttpTarget | PythonTarget | None, info: ValidationInfo) -> HttpTarget | PythonTarget | None:
        provider, block = info.data.get("provider"), info.field_name
        if provider == block and value is None:
            raise ValueError(f"required for provider {block}")
        if provider not in (None, block) and value is not None:
            raise ValueError(f"{block} is only valid for provider {block}")
        if isinstance(value, HttpTarget) and "settings" in info.data:
            slots, declared = value.setting_slots(), info.data["settings"].keys()
            if unknown := slots - declared - RUN_SLOTS:
                raise ValueError(f"body: unknown slot {{{{{min(unknown)}}}}}; it needs a default under settings. Built in: "
                                 + ", ".join(f"{{{{{name}}}}}" for name in sorted(CASE_SLOTS | RUN_SLOTS)))
            if unused := declared - slots:
                raise ValueError(f"body: setting {min(unused)} has no {{{{{min(unused)}}}}} slot, so it would change nothing")
        return value

    @property
    def saved_key(self) -> str:
        """The key kept in the app; it is used instead of the environment variable."""
        return self._saved_key

    def with_key(self, key: str) -> "TargetConfig":
        copy = self.model_copy()
        copy._saved_key = key
        return copy

    def takes_key(self) -> bool:
        return bool(self.api_key_env or (self.http and self.http.auth and self.http.auth.token_env))

    def accepted_settings(self) -> Settings:
        return accepted_settings(self.provider, self.settings)

    def not_sent(self) -> list[str]:
        """Generation settings of a job that never reach this target."""
        if self.http is None:
            return []
        filled = self.http.setting_slots() - self.settings.keys()
        return [name for name, slot in (("temperature", "temperature"), ("max_output_tokens", "max_tokens")) if slot not in filled]


def accepted_settings(provider: str, declared: Settings | None = None) -> Settings:
    """Every setting a job may change, with the value it has when the job does not."""
    return {**({SYSTEM_PROMPT: ""} if provider in MODEL_SERVERS else {}), **(declared or {})}


def _kind(value: SettingValue) -> str:
    return "true or false" if isinstance(value, bool) else "text" if isinstance(value, str) else "a number"


def resolve_settings(accepted: Settings, given: Settings) -> Settings:
    """The full settings of one job: what it was given on top of the accepted defaults."""
    for name, value in given.items():
        if name not in accepted:
            raise ValueError(f"unknown setting {name}; available: {', '.join(accepted) or 'none'}")
        if _kind(value) != _kind(accepted[name]):
            raise ValueError(f"setting {name} must be {_kind(accepted[name])}")
    return {**accepted, **given}


class Defaults(_Section):
    temperature: Temperature = 0.0
    max_tokens: MaxOutputTokens = DEFAULT_MAX_TOKENS
    repeat_count: RepeatCount = 1
    timeout: TimeoutSeconds = DEFAULT_TIMEOUT_SECONDS
    seed: Seed = 42
    top_p: TopP | None = None

    def job_fields(self) -> dict[str, float | int | None]:
        return {"temperature": self.temperature, "max_output_tokens": self.max_tokens, "repeat_count": self.repeat_count,
                "timeout_seconds": self.timeout, "seed": self.seed, "top_p": self.top_p}


class DatasetConfig(_Section):
    id: Slug
    path: str = Field(min_length=1)
    version: str | None = None
    limit: int | None = Field(default=None, ge=1)
    quarantine: list[Annotated[str, Field(min_length=1)]] = Field(
        default_factory=list, description="Case ids that run and are reported but do not count in the `llmrel run` gates.")


class RunConfig(_Section):
    version: Literal[1]
    targets: list[TargetConfig] = Field(min_length=1)
    defaults: Defaults = Field(default_factory=Defaults)
    datasets: list[DatasetConfig] = Field(default_factory=list, description="Files for `llmrel run`; test sets kept in the app need no entry.")

    @field_validator("targets", "datasets")
    @classmethod
    def _unique_ids(cls, items: list, info: ValidationInfo) -> list:
        ids = [item.id for item in items]
        duplicates = sorted({item_id for item_id in ids if ids.count(item_id) > 1})
        if duplicates:
            raise ValueError(f"duplicate {info.field_name.rstrip('s')} id {', '.join(map(repr, duplicates))}")
        return items
