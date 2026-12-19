"""Run configuration (`llmrel.yaml`) and the job parameter bounds it shares with the evaluation-job API."""

from __future__ import annotations

from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator

Provider = Literal["mock", "ollama", "local", "openai_compatible"]
Temperature = Annotated[float, Field(ge=0)]
MaxOutputTokens = Annotated[int, Field(ge=1, le=1024)]
TimeoutSeconds = Annotated[float, Field(ge=5.0, le=300.0)]
RepeatCount = Annotated[int, Field(ge=1, le=100)]  # each repeat multiplies every case
Seed = Annotated[int, Field(ge=0, le=2**31 - 1)]
TopP = Annotated[float, Field(gt=0, le=1)]

Slug = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")]


class _Section(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False, hide_input_in_errors=True)


class TargetConfig(_Section):
    id: Slug
    provider: Provider
    model: str = Field(min_length=1)
    model_version: str = ""
    base_url: str | None = None
    api_key_env: Annotated[str | None, Field(pattern=r"^[A-Z_][A-Z0-9_]*$")] = None

    @field_validator("base_url", "api_key_env")
    @classmethod
    def _endpoint_only_for_openai_compatible(cls, value: str | None, info: ValidationInfo) -> str | None:
        if value is not None and info.data.get("provider", "openai_compatible") != "openai_compatible":
            raise ValueError(f"{info.field_name} is only valid for provider openai_compatible")
        return value

    @field_validator("base_url", mode="before")
    @classmethod
    def _plain_http_url(cls, value: str | None) -> str | None:
        if not isinstance(value, str):
            return value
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
            raise ValueError("must not embed credentials; use api_key_env")
        return value


class Defaults(_Section):
    temperature: Temperature = 0.0
    max_tokens: MaxOutputTokens = 128
    repeat_count: RepeatCount = 1
    timeout: TimeoutSeconds = 30.0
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


class RunConfig(_Section):
    version: Literal[1]
    targets: list[TargetConfig] = Field(min_length=1)
    defaults: Defaults = Field(default_factory=Defaults)
    datasets: list[DatasetConfig] = Field(min_length=1)

    @field_validator("targets", "datasets")
    @classmethod
    def _unique_ids(cls, items: list, info: ValidationInfo) -> list:
        ids = [item.id for item in items]
        duplicates = sorted({item_id for item_id in ids if ids.count(item_id) > 1})
        if duplicates:
            raise ValueError(f"duplicate {info.field_name.rstrip('s')} id {', '.join(map(repr, duplicates))}")
        return items
