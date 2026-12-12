"""Declarative configuration shared by CLI, HTTP and experiments."""

from pathlib import Path

from ci_triage.pipeline import TriagePipeline

from .factory import build_pipeline
from .loader import list_pipeline_configs, load_pipeline_config
from .schemas import ComponentConfig, PipelineConfig

__all__ = [
    "ComponentConfig",
    "PipelineConfig",
    "build_pipeline",
    "list_pipeline_configs",
    "load_pipeline",
    "load_pipeline_config",
]


def load_pipeline(name_or_path: str | Path) -> TriagePipeline:
    return build_pipeline(load_pipeline_config(name_or_path))
