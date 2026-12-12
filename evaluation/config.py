"""Production pipeline references and legacy catalogues for trusted experiments."""

import importlib
import itertools
import tomllib
from pathlib import Path
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ci_triage.configuration import PipelineConfig, build_pipeline, load_pipeline_config
from ci_triage.configuration.loader import is_config_path
from ci_triage.contracts import ModelInfo

STAGES = ("compression", "diagnosis", "decision", "end_to_end")


class Spec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(pattern=r"^[a-zA-Z0-9_-]+$")
    factory: str
    kwargs: dict = Field(default_factory=dict)
    artifacts: list[str] = Field(default_factory=list)

    def build(self, **injected):
        module, name = self.factory.split(":", 1)
        factory = getattr(importlib.import_module(module), name)
        if self.kwargs.keys() & injected.keys():
            raise ValueError(f"{self.name}: kwargs conflict with injected components")
        return factory(**self.kwargs, **injected)


class PipelineSpec(Spec):
    compressor: str | None = None
    diagnoser: str | None = None
    policy: str | None = None
    model: ModelInfo = Field(default_factory=lambda: ModelInfo(name="rules", version="0.1.0"))

    @model_validator(mode="after")
    def references(self):
        values = [self.compressor, self.diagnoser, self.policy]
        if any(values) and not all(values):
            raise ValueError("A composed pipeline requires compressor, diagnoser and policy")
        return self


class ConfiguredPipeline(BaseModel):
    """Snapshot of a selected production definition; never an arbitrary factory."""

    source: str
    config: PipelineConfig

    @property
    def name(self):
        return self.config.name


class Suite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    seed: int = Field(default=42, ge=0, le=2**32 - 1)
    max_tokens: int = Field(default=4096, gt=0)
    tokenizer: Spec | None = None
    compressors: list[Spec] = Field(default_factory=list)
    diagnosers: list[Spec] = Field(default_factory=list)
    policies: list[Spec] = Field(default_factory=list)
    pipelines: list[str | PipelineSpec] = Field(default_factory=list)
    local_fix_success_rate: Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)] | None = None

    @model_validator(mode="after")
    def unique_names(self):
        for category in ("compressors", "diagnosers", "policies", "pipelines"):
            names = [spec if isinstance(spec, str) else spec.name for spec in getattr(self, category)]
            if len(names) != len(set(names)):
                raise ValueError(f"Duplicate names in {category}")
        for pipeline in self.pipelines:
            if isinstance(pipeline, str):
                continue
            for key, category in (("compressor", "compressors"), ("diagnoser", "diagnosers"), ("policy", "policies")):
                ref = getattr(pipeline, key)
                if ref is not None and ref not in {s.name for s in getattr(self, category)}:
                    raise ValueError(f"Unknown {key}: {ref}")
        return self

    @classmethod
    def read(cls, path: Path):
        path = Path(path).expanduser().resolve()
        with path.open("rb") as stream:
            data = tomllib.load(stream)
        # Pipeline references are relative to the experiment, while model_name
        # inside a pipeline retains its MODELS_DIR contract.
        data["pipelines"] = [
            str((path.parent / Path(p).expanduser()).resolve()) if isinstance(p, str) and is_config_path(p) else p
            for p in data.get("pipelines", [])
        ]
        return cls.model_validate(data)

    def experiments(self, stages):
        experiments = []
        for stage in stages:
            if stage not in STAGES:
                raise ValueError(f"Unknown stage: {stage}")
            if stage == "end_to_end":
                for pipeline in self.pipelines:
                    if isinstance(pipeline, str):
                        pipeline = ConfiguredPipeline(source=pipeline, config=load_pipeline_config(pipeline))
                    experiments.append((stage, pipeline.name, {"pipeline": pipeline}))
            else:
                axes = {"compressor": self.compressors}
                if stage in ("diagnosis", "decision"):
                    axes["diagnoser"] = self.diagnosers
                if stage == "decision":
                    axes["policy"] = self.policies
                for combination in itertools.product(*axes.values()):
                    experiments.append(
                        (stage, "--".join(s.name for s in combination), dict(zip(axes, combination, strict=True)))
                    )
            if not any(item[0] == stage for item in experiments):
                raise ValueError(f"No components configured for {stage}")
        ids = [(stage, name) for stage, name, _ in experiments]
        if len(set(ids)) != len(ids):
            raise ValueError("Ambiguous experiment names; rename components")
        return experiments

    def dependencies(self, specs):
        """Only load/hash assets used by the selected experiment."""
        if "pipeline" not in specs:
            if self.tokenizer is None:
                raise ValueError("Component evaluations require a tokenizer")
            return [self.tokenizer, *specs.values()]
        pipeline = specs["pipeline"]
        if isinstance(pipeline, ConfiguredPipeline):
            return [pipeline]
        if pipeline.compressor is None:
            return [pipeline]
        return [pipeline, *self.dependencies(self.pipeline_components(pipeline))]

    def pipeline_components(self, pipeline):
        return {
            key: next(s for s in getattr(self, category) if s.name == getattr(pipeline, key))
            for key, category in (("compressor", "compressors"), ("diagnoser", "diagnosers"), ("policy", "policies"))
        }

    def build(self, specs):
        if "pipeline" in specs:
            spec = specs["pipeline"]
            if isinstance(spec, ConfiguredPipeline):
                return {"pipeline": build_pipeline(spec.config)}
            if spec.compressor is None:
                return {"pipeline": spec.build()}
            components = self.build(self.pipeline_components(spec))
            components["classifier"] = components.pop("diagnoser")
            return {"pipeline": spec.build(model_info=spec.model, **components)}
        if self.tokenizer is None:
            raise ValueError("Component evaluations require a tokenizer")
        return {
            "tokenizer": self.tokenizer.build(),
            "max_tokens": self.max_tokens,
            **{name: spec.build() for name, spec in specs.items()},
        }
