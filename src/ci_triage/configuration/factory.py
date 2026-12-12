"""Resource preflight and the single production pipeline factory."""

import tomllib
from pathlib import Path

from ci_triage import paths
from ci_triage.pipeline import TriagePipeline
from ci_triage.protocols import compression_settings

from .registry import REGISTRIES, component_kwargs, resolve_component
from .schemas import PipelineConfig


def asset_metadata(reference: str) -> dict:
    with paths.ASSETS_CONFIG.open("rb") as stream:
        manifest = tomllib.load(stream)
    category, name = reference.split(".", 1)
    entries = manifest.get(category, {})
    entry = entries.get(name) if isinstance(entries, dict) else None
    if not isinstance(entry, dict):
        raise ValueError(f"Unknown asset {reference!r} in {paths.ASSETS_CONFIG}")
    for key in ("revision", "filename"):
        value = entry.get(key)
        if not isinstance(value, str) or not value or value in (".", "..") or "/" in value or "\\" in value:
            raise ValueError(f"{paths.ASSETS_CONFIG}: invalid {reference}.{key}")
    return dict(entry)


def describe_pipeline(config: PipelineConfig, *, check_resources: bool = False) -> dict:
    """Effective arguments and asset provenance, with no imports of inference backends.

    Relative model_name paths retain the existing MODELS_DIR contract, even for
    external pipeline TOMLs. Declared hashes are provenance, not runtime verification.
    """
    config = PipelineConfig.model_validate(config.model_dump())
    effective = config.model_dump(mode="json")
    resources = {}
    for category in REGISTRIES:
        component = getattr(config, category)
        kwargs = component_kwargs(category, component.type, component.kwargs)
        entry = None
        if "asset" in kwargs:
            reference = kwargs.pop("asset")
            try:
                entry = {"asset": reference, **asset_metadata(reference)}
            except ValueError as exc:
                raise ValueError(f"Pipeline {config.name}, {category}: {exc}") from exc
            kwargs["model_name"] = str(Path(entry["revision"]) / entry["filename"])
        if "model_name" in kwargs:
            path = (paths.MODELS_DIR / Path(kwargs["model_name"]).expanduser()).resolve()
            kwargs["model_name"] = str(path)
            resources[category] = {**(entry or {}), "path": str(path)}
            if check_resources:
                exists = path.is_dir() if component.type == "huggingface" else path.is_file()
                if not exists:
                    raise FileNotFoundError(
                        f"Pipeline {config.name}, {category}: local model not found: {path}. "
                        "Place the acquired and verified model at this path, or set MODELS_DIR/model_name. "
                        "Model release downloads are not available yet; no automatic download is performed."
                    )
        effective[category]["kwargs"] = kwargs
    return {"config": effective, "resources": resources}


def close_components(*components) -> None:
    """Release owned backend handles between experiments or at service shutdown."""
    seen = set()
    for component in components:
        if isinstance(component, TriagePipeline):
            close_components(component.tokenizer, component.compressor, component.classifier, component.policy)
            continue
        for resource in (component, getattr(component, "model", None), getattr(component, "tokenizer", None)):
            if resource is not None and id(resource) not in seen:
                seen.add(id(resource))
                close = getattr(resource, "close", None)
                if callable(close):
                    close()


def build_pipeline(config: PipelineConfig) -> TriagePipeline:
    # Validate *all* arguments and local files before constructing even a tokenizer.
    effective = describe_pipeline(config, check_resources=True)["config"]
    components = {}
    complete = False
    try:
        # The llama-cpp diagnoser supplies its own vocabulary. Do not load a second GGUF.
        categories = ["diagnoser", "tokenizer", "compressor", "policy"]
        for category in categories:
            if category == "tokenizer" and effective["diagnoser"]["type"] == "llama-cpp":
                from ci_triage.diagnosis.qwen_prompt import PromptTokenizer

                components[category] = PromptTokenizer(components["diagnoser"].model)
                continue
            spec = effective[category]
            factory = resolve_component(category, spec["type"])
            try:
                components[category] = factory(**spec["kwargs"])
            except ImportError as exc:
                raise ImportError(
                    f"Pipeline {config.name}, {category}: missing backend dependency. "
                    "Install project dependencies (uv sync --extra inference for llama-cpp)."
                ) from exc
            except (ValueError, TypeError, OSError) as exc:
                raise ValueError(f"Pipeline {config.name}, {category}: {exc}") from exc
        compression_settings(components["diagnoser"], components["tokenizer"], config.compression_max_tokens)
        pipeline = TriagePipeline(
            tokenizer=components["tokenizer"],
            compressor=components["compressor"],
            classifier=components["diagnoser"],
            policy=components["policy"],
            model_info=config.model.model_copy(deep=True),
            max_tokens=config.compression_max_tokens,
        )
        complete = True
        return pipeline
    finally:
        if not complete:
            close_components(*components.values())
