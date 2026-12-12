"""Explicit, immutable component catalogue. Import only lightweight local classes."""

import importlib
import inspect
import re
from types import MappingProxyType

from pydantic import TypeAdapter, ValidationError

TOKENIZERS = MappingProxyType(
    {
        "llama-cpp": "ci_triage.tokenizer:LlamaCppTokenizer",
        "huggingface": "ci_triage.tokenizer:HuggingFaceTokenizer",
    }
)
COMPRESSORS = MappingProxyType(
    {
        "identity": "ci_triage.compression.compressors.identity_compressor:IdentityCompressor",
        "head-tail": "ci_triage.compression.compressors.base_compressor:BaseCompressor",
        "positive-rules": "ci_triage.compression.compressors.positive_rule_compressor:PositiveRuleCompressor",
    }
)
DIAGNOSERS = MappingProxyType(
    {
        "rules": "ci_triage.diagnosis.rule_based_diagnoser:RuleBasedDiagnoser",
        "llama-cpp": "ci_triage.diagnosis.llama_cpp_diagnoser:LlamaCppDiagnoser",
    }
)
POLICIES = MappingProxyType({"rules": "ci_triage.decision.rule_based_policy:RuleBasedDecisionPolicy"})
REGISTRIES = MappingProxyType(
    {
        "tokenizer": TOKENIZERS,
        "compressor": COMPRESSORS,
        "diagnoser": DIAGNOSERS,
        "policy": POLICIES,
    }
)


def resolve_component(category: str, identifier: str):
    registry = REGISTRIES[category]
    if identifier not in registry:
        raise ValueError(f"Unknown {category} {identifier!r}; valid identifiers: {', '.join(sorted(registry))}")
    module, name = registry[identifier].split(":")
    return getattr(importlib.import_module(module), name)


def compressor_identifier(value: str) -> str:
    """Compatibility for the exporter's old --compressor argument, without arbitrary imports."""
    for identifier, reference in COMPRESSORS.items():
        if value in (identifier, reference):
            return identifier
    raise ValueError(f"Unregistered compressor {value!r}; valid identifiers: {', '.join(COMPRESSORS)}")


def component_kwargs(category: str, identifier: str, kwargs: dict) -> dict:
    """Validate arguments without constructing objects or accessing model files.

    Include constructor defaults in the returned copy for reproducibility. Asset
    references remain symbolic until factory preflight.
    """
    factory = resolve_component(category, identifier)
    arguments = dict(kwargs)
    asset = arguments.pop("asset", None)
    uses_asset = "asset" in kwargs
    if uses_asset:
        if identifier != "llama-cpp" or category not in ("tokenizer", "diagnoser"):
            raise ValueError("asset is only supported by llama-cpp tokenizer/diagnoser")
        if "model_name" in arguments:
            raise ValueError("asset and model_name are mutually exclusive")
        if not isinstance(asset, str) or not re.fullmatch(r"models\.[A-Za-z0-9_-]+", asset):
            raise ValueError("asset must be a reference such as models.base")
        arguments["model_name"] = asset  # Placeholder for signature/type validation only.
    signature = inspect.signature(factory)
    try:
        bound = signature.bind(**arguments)
    except TypeError as exc:
        raise ValueError(str(exc)) from exc
    bound.apply_defaults()
    for key, value in bound.arguments.items():
        annotation = signature.parameters[key].annotation
        if annotation is not inspect.Parameter.empty:
            try:
                TypeAdapter(annotation).validate_python(value, strict=True)
            except ValidationError as exc:
                raise ValueError(f"kwargs.{key}: {exc}") from exc
    arguments = {}

    for key, value in bound.arguments.items():
        kind = signature.parameters[key].kind

        if kind == inspect.Parameter.VAR_KEYWORD:
            arguments.update(value)
        elif kind != inspect.Parameter.VAR_POSITIONAL:
            arguments[key] = value
    if "model_name" in arguments and not arguments["model_name"].strip():
        raise ValueError("model_name must not be empty")
    if category == "diagnoser" and identifier == "llama-cpp":
        if not 0 < arguments["max_tokens"] < arguments["n_ctx"]:
            raise ValueError("Require 0 < max_tokens < n_ctx")
        if arguments["n_threads"] is not None and arguments["n_threads"] <= 0:
            raise ValueError("n_threads must be positive")
        if arguments["n_gpu_layers"] < -1:
            raise ValueError("n_gpu_layers must be >= -1")
    if category == "diagnoser" and identifier == "rules":
        if not all(0 <= arguments[key] <= 1 for key in ("min_strength", "min_margin")):
            raise ValueError("min_strength and min_margin must be between 0 and 1")
    if category == "policy" and identifier == "rules":
        if not 0 <= arguments["min_confidence"] <= arguments["retry_confidence"] <= 1:
            raise ValueError("Require 0 <= min_confidence <= retry_confidence <= 1")
    if uses_asset:
        arguments.pop("model_name")
        arguments["asset"] = asset
    return arguments
