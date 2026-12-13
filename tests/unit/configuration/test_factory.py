import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from ci_triage import paths
from ci_triage.configuration import build_pipeline, load_pipeline, load_pipeline_config
from ci_triage.configuration.factory import close_components, describe_pipeline
from ci_triage.contracts import TriageRequest


@pytest.mark.parametrize("variant", ["base", "tuned"])
@pytest.mark.parametrize("size,asset_size", [("0-6", "sm"), ("1-7", "md")])
def test_assets_and_arguments_and_metadata(backend, request_payload, variant, size, asset_size):
    config = load_pipeline_config(f"qwen3-{variant}-{size}")
    original = config.model_dump()
    pipeline = build_pipeline(config)
    assert len(backend.instances) == 1
    model = backend.instances[0]
    assert pipeline.tokenizer.backend is model
    assert Path(model.kwargs["model_path"]) == backend.assets[f"{variant}_{asset_size}"]
    assert model.kwargs["n_ctx"] == 4096 and model.kwargs["n_threads"] == 8
    assert model.kwargs["n_gpu_layers"] == 0
    assert config.model_dump() == original
    result = pipeline.run(TriageRequest.model_validate(request_payload))
    assert result.cause == "type" and result.action == "escalate"
    assert result.evidence[0].text == "error TS2322: bad type"
    assert result.model == config.model
    close_components(pipeline)
    assert all(item.closed for item in backend.instances)


@pytest.mark.parametrize("absolute", [False, True])
def test_experimental_models(backend, absolute):
    config = load_pipeline_config("qwen3-tuned-1-7")
    path = backend.model_dir / "experiment.gguf"
    path.write_bytes(b"model")
    config.diagnoser.kwargs.pop("asset")
    config.diagnoser.kwargs["model_name"] = str(path) if absolute else "experiment.gguf"
    pipeline = build_pipeline(config)
    assert backend.instances[-1].kwargs["model_path"] == str(path)
    close_components(pipeline)


def test_all_resources_checked_before_loading_any_model(backend):
    (backend.model_dir / "models-v1.0.0/Qwen3-1.7b-tuned-Q4_K_M.gguf").unlink()
    with pytest.raises(FileNotFoundError, match="diagnoser.*tuned.*MODELS_DIR"):
        load_pipeline("qwen3-tuned-1-7")
    assert not backend.instances


def test_mutated_config_revalidated_before_loading(backend):
    config = load_pipeline_config("qwen3-tuned-1-7")
    config.policy.kwargs["min_confidence"] = 2
    with pytest.raises(ValueError, match="policy"):
        build_pipeline(config)
    assert not backend.instances


def test_invalid_asset_before_loading(backend, tmp_path, monkeypatch):
    config = load_pipeline_config("qwen3-base-1-7")
    config.diagnoser.kwargs["asset"] = "models.missing"
    with pytest.raises(ValueError, match="Unknown asset"):
        build_pipeline(config)
    assert not backend.instances
    manifest = tmp_path / "assets.toml"
    manifest.write_text('[models.base_sm]\nrevision="../escape"\nfilename="model.gguf"')
    monkeypatch.setattr(paths, "ASSETS_CONFIG", manifest)
    with pytest.raises(ValueError, match="revision"):
        load_pipeline("positive-rules")
    assert not backend.instances


def test_effective_budget_and_failure_cleanup(backend):
    config = load_pipeline_config("qwen3-base-1-7")
    config.diagnoser.kwargs.update(n_ctx=256, max_tokens=192)
    with pytest.raises(ValueError, match="Context cannot hold"):
        build_pipeline(config)
    assert backend.instances and all(item.closed for item in backend.instances)


def test_description_records_defaults_and_declared_assets(backend):
    config = load_pipeline_config("qwen3-tuned-1-7")
    config.policy.kwargs = {}
    description = describe_pipeline(config)
    assert description["config"]["policy"]["kwargs"] == {"min_confidence": 0.8, "retry_confidence": 0.95}
    assert description["resources"]["diagnoser"]["asset"] == "models.tuned_md"
    assert description["resources"]["diagnoser"]["sha256"] == backend.manifest["models"]["tuned_md"]["sha256"]
    assert Path(description["resources"]["tokenizer"]["path"]).is_file()
    assert not backend.instances


def test_identity_retains_over_budget_log(backend, request_payload):
    config = load_pipeline_config("identity-rules")
    config.compression_max_tokens = 1
    pipeline = build_pipeline(config)
    result = pipeline.run(TriageRequest.model_validate(request_payload))
    assert result.cause == "type"
    close_components(pipeline)


def test_huggingface_tokenizer_stays_local(backend, monkeypatch):
    directory = backend.model_dir / "local-hf"
    directory.mkdir()
    calls = []

    def from_pretrained(path, **kwargs):
        calls.append((path, kwargs))
        return SimpleNamespace(encode=lambda text, **_: list(text.encode()))

    monkeypatch.setitem(
        sys.modules,
        "transformers",
        SimpleNamespace(
            AutoTokenizer=SimpleNamespace(from_pretrained=from_pretrained),
        ),
    )
    config = load_pipeline_config("positive-rules")
    config.tokenizer.type = "huggingface"
    config.tokenizer.kwargs = {"model_name": "local-hf"}
    pipeline = build_pipeline(config)
    assert calls == [(directory, {"local_files_only": True, "use_fast": True})]
    assert not backend.instances
    close_components(pipeline)


def test_constructor_failure_releases_previously_loaded_backend(backend, monkeypatch):
    from ci_triage.diagnosis.llama_cpp_diagnoser import LlamaCppDiagnoser

    def fail(
        self,
        model_name: str,
        *,
        n_ctx: int = 4096,
        max_tokens: int = 192,
        n_gpu_layers: int = 0,
        n_threads: int | None = None,
    ):
        raise ValueError("bad model")

    monkeypatch.setattr(LlamaCppDiagnoser, "__init__", fail)
    with pytest.raises(ValueError, match="qwen3-tuned-1-7, diagnoser: bad model"):
        load_pipeline("qwen3-tuned-1-7")
    assert not backend.instances
