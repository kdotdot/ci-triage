"""Pipeline structure and constructor validation, independent of installed weights."""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator

from ci_triage.contracts import ModelInfo

from .registry import component_kwargs


class ComponentConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_-]*$")
    kwargs: dict[str, Any] = Field(default_factory=dict)


class PipelineConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_-]*$")
    schema_version: Literal[1] = 1
    compression_max_tokens: int = Field(gt=0, strict=True)
    model: ModelInfo
    tokenizer: ComponentConfig
    compressor: ComponentConfig
    diagnoser: ComponentConfig
    policy: ComponentConfig

    @field_validator("schema_version", mode="before")
    @classmethod
    def integer_version(cls, value):
        if type(value) is not int:
            raise ValueError("schema_version must be integer 1")
        return value

    @field_validator("tokenizer", "compressor", "diagnoser", "policy")
    @classmethod
    def valid_component(cls, component: ComponentConfig, info: ValidationInfo):
        component_kwargs(info.field_name, component.type, component.kwargs)
        return component
