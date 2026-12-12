"""Load packaged names or explicit TOML paths, never guessing a missing path."""

import tomllib
from importlib.resources import files
from pathlib import Path

from pydantic import ValidationError

from .schemas import PipelineConfig


def is_config_path(value: str | Path) -> bool:
    return isinstance(value, Path) or "/" in value or "\\" in value or value.endswith(".toml")


def list_pipeline_configs() -> list[str]:
    directory = files("ci_triage").joinpath("configs", "pipelines")
    return sorted(item.name[:-5] for item in directory.iterdir() if item.name.endswith(".toml") and item.is_file())


def load_pipeline_config(name_or_path: str | Path) -> PipelineConfig:
    if is_config_path(name_or_path):
        source = Path(name_or_path).expanduser()
    else:
        if name_or_path not in list_pipeline_configs():
            raise ValueError(f"Unknown pipeline {name_or_path!r}; available: {', '.join(list_pipeline_configs())}")
        source = files("ci_triage").joinpath("configs", "pipelines", f"{name_or_path}.toml")
    try:
        with source.open("rb") as stream:
            data = tomllib.load(stream)
        return PipelineConfig.model_validate(data)
    except FileNotFoundError as exc:
        raise FileNotFoundError(f"Pipeline configuration not found: {source}") from exc
    except (tomllib.TOMLDecodeError, ValidationError) as exc:
        raise ValueError(f"Invalid pipeline configuration {source}: {exc}") from exc
