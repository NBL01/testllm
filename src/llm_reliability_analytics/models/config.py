"""Run configuration (`llmrel.yaml`) and the job parameter bounds it shares with the evaluation-job API."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator

Provider = Literal["mock", "ollama", "local", "openai_compatible"]
Temperature = Annotated[float, Field(ge=0)]
MaxOutputTokens = Annotated[int, Field(ge=1, le=1024)]
TimeoutSeconds = Annotated[float, Field(ge=5.0, le=300.0)]
RepeatCount = Annotated[int, Field(ge=1, le=100)]  # each repeat multiplies every case

Slug = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")]


class _Section(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)


class TargetConfig(_Section):
    id: Slug
    provider: Provider
    model: str = Field(min_length=1)
    model_version: str = ""


class Defaults(_Section):
    temperature: Temperature = 0.0
    max_tokens: MaxOutputTokens = 128
    repeat_count: RepeatCount = 1
    timeout: TimeoutSeconds = 30.0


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
