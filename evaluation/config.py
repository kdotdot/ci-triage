"""Evaluation suites reference the same pipeline definitions as CLI and HTTP."""

import tomllib
from pathlib import Path
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ci_triage.configuration import PipelineConfig, build_pipeline, load_pipeline_config
from ci_triage.configuration.loader import is_config_path


class ConfiguredPipeline(BaseModel):
    source: str
    config: PipelineConfig

    @property
    def name(self):
        return self.config.name

    def build(self):
        return build_pipeline(self.config)


class FrontierConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    directory: Path
    model: str = Field(min_length=1)
    max_tokens: int = Field(gt=0)
    compression_max_tokens: int = Field(gt=0)


class Suite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    seed: int = Field(default=42, ge=0, le=2**32 - 1)
    pipelines: list[str] = Field(min_length=1)
    local_fix_success_rate: Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)] | None = None
    frontier_reference: Path | None = None
    frontier: FrontierConfig | None = None

    @model_validator(mode="after")
    def unique_names(self):
        if len(set(self.pipelines)) != len(self.pipelines):
            raise ValueError("Duplicate pipeline references")
        return self

    @classmethod
    def read(cls, path: Path):
        path = Path(path).expanduser().resolve()
        with path.open("rb") as stream:
            data = tomllib.load(stream)
        data["pipelines"] = [
            str((path.parent / Path(p).expanduser()).resolve()) if isinstance(p, str) and is_config_path(p) else p
            for p in data.get("pipelines", [])
        ]
        if data.get("frontier_reference"):
            data["frontier_reference"] = (path.parent / Path(data["frontier_reference"]).expanduser()).resolve()
        if isinstance(data.get("frontier"), dict) and "directory" in data["frontier"]:
            directory = Path(data["frontier"]["directory"]).expanduser()
            data["frontier"]["directory"] = (path.parent / directory).resolve()
        return cls.model_validate(data)

    def experiments(self, names=None):
        selected = [ConfiguredPipeline(source=p, config=load_pipeline_config(p)) for p in self.pipelines]
        available = [p.name for p in selected]
        if len(set(available)) != len(available):
            raise ValueError("Ambiguous experiment names; rename pipelines")
        if names is not None:
            if set(names) - set(available):
                raise ValueError(f"Unknown experiments: {set(names) - set(available)}")
            selected = [p for p in selected if p.name in names]
        if not selected:
            raise ValueError("Empty experiment selection")
        return selected
