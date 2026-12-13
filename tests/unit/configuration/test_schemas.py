import pytest
from pydantic import ValidationError

from ci_triage.configuration import ComponentConfig, PipelineConfig, load_pipeline_config


@pytest.mark.parametrize(
    "field,value",
    [
        ("name", ""),
        ("name", "  "),
        ("schema_version", 2),
        ("schema_version", True),
        ("schema_version", 1.0),
        ("compression_max_tokens", 0),
        ("compression_max_tokens", -1),
        ("compression_max_tokens", True),
        ("compression_max_tokens", "4096"),
        ("extra", "value"),
    ],
)
def test_invalid_fields(field, value):
    data = load_pipeline_config("positive-rules").model_dump()
    data[field] = value
    with pytest.raises(ValidationError):
        PipelineConfig.model_validate(data)


@pytest.mark.parametrize("field", ["model", "tokenizer", "compressor", "diagnoser", "policy"])
def test_required_fields(field):
    data = load_pipeline_config("positive-rules").model_dump()
    del data[field]
    with pytest.raises(ValidationError):
        PipelineConfig.model_validate(data)


def test_component_structure():
    first, second = ComponentConfig(type="rules"), ComponentConfig(type="rules")
    first.kwargs["x"] = 1
    assert second.kwargs == {}
    for data in ({"type": ""}, {"type": " "}, {"type": "rules", "factory": "evil:code"}):
        with pytest.raises(ValidationError):
            ComponentConfig.model_validate(data)


@pytest.mark.parametrize(
    "category,kwargs",
    [
        ("compressor", {"unrecognized": 1}),
        ("tokenizer", {"asset": "models.base_sm", "model_name": "other"}),
        ("tokenizer", {"asset": "dataset"}),
        ("tokenizer", {"asset": None}),
        ("tokenizer", {"model_name": " "}),
        ("diagnoser", {"min_strength": 2}),
        ("diagnoser", {"min_margin": float("nan")}),
        ("diagnoser", {"min_strength": "0.6"}),
        ("policy", {"min_confidence": 0.9, "retry_confidence": 0.8}),
        ("policy", {"max_retries": 10}),
        ("policy", {"asset": "models.base_sm"}),
    ],
)
def test_bad_constructor_arguments(category, kwargs):
    data = load_pipeline_config("positive-rules").model_dump()
    data[category]["kwargs"] = kwargs
    with pytest.raises(ValidationError, match=category):
        PipelineConfig.model_validate(data)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"n_ctx": 0},
        {"max_tokens": 4096},
        {"max_tokens": 0},
        {"n_threads": 0},
        {"n_threads": True},
        {"n_ctx": "4096"},
        {"n_gpu_layers": -2},
    ],
)
def test_inference_arguments(kwargs):
    data = load_pipeline_config("qwen3-base-1-7").model_dump()
    data["diagnoser"]["kwargs"].update(kwargs)
    with pytest.raises(ValidationError, match="diagnoser"):
        PipelineConfig.model_validate(data)


@pytest.mark.parametrize("size", ["0-6", "1-7"])
def test_experimental_equivalence(size):
    base, tuned = [load_pipeline_config(f"qwen3-{variant}-{size}").model_dump() for variant in ("base", "tuned")]
    for data in (base, tuned):
        data.pop("name")
        data.pop("model")
        data["diagnoser"]["kwargs"].pop("asset")
    assert base == tuned
    rules = [
        load_pipeline_config(name).model_dump() for name in ("identity-rules", "head-tail-rules", "positive-rules")
    ]
    for data in rules:
        data.pop("name")
        data.pop("compressor")
    assert rules[0] == rules[1] == rules[2]
