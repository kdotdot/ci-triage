import json
from importlib.resources import files
from types import SimpleNamespace

import pytest

from ci_triage.configuration import load_pipeline_config
from ci_triage.contracts import AnnotationRecord, TriageRequest
from ci_triage.models import Split
from evaluation import config as evaluation_config
from evaluation.config import ConfiguredPipeline, Suite
from evaluation.runner import evaluate_suite


def test_production_evaluation_provenance_and_sequential_release(backend, request_payload, tmp_path, monkeypatch):
    root = tmp_path / "dataset"
    (root / "splits").mkdir(parents=True)
    (root / "splits/train_manifest.jsonl").write_text('{"id":"sample"}\n')
    request = TriageRequest.model_validate(request_payload)
    record = AnnotationRecord(
        schemaVersion="1",
        sampleId="sample",
        createdAt="2026-12-11T00:00:00Z",
        modelName=None,
        promptVersion=None,
        reviewStatus="verified",
        annotation={"cause": "type", "action": "escalate", "rootCause": "Type error", "evidenceLines": [2]},
    )
    loader = SimpleNamespace(dataset_dir=root, iter_samples=lambda _: iter([(request, record)]))
    experiment = tmp_path / "experiment.toml"
    experiment.write_text('pipelines=["qwen3-base", "qwen3-tuned"]\n')
    suite = Suite.read(experiment)
    build = evaluation_config.build_pipeline
    built = []

    def checked_build(config):
        assert all(model.closed for model in backend.instances)
        built.append(config.name)
        return build(config)

    monkeypatch.setattr(evaluation_config, "build_pipeline", checked_build)
    output = tmp_path / "results"
    results = evaluate_suite(
        suite,
        loader=loader,
        split=Split.TRAIN,
        output=output,
        config_path=experiment,
        stages=["end_to_end"],
    )
    assert built == ["qwen3-base", "qwen3-tuned"]
    assert all(result["failed"] == 0 for result in results)
    assert all(model.closed for model in backend.instances)
    metadata = json.loads((output / "run.json").read_text())
    provenance = metadata["reproducibility"]
    assert len(provenance["artifact_hashes"]) == 2
    recorded = provenance["pipelines"]["qwen3-tuned"]
    assert recorded["resources"]["diagnoser"]["asset"] == "models.tuned"
    assert recorded["resources"]["diagnoser"]["sha256"] == "..."
    assert recorded["config"]["diagnoser"]["kwargs"]["n_ctx"] == 4096
    assert recorded["config"]["model"] == load_pipeline_config("qwen3-tuned").model.model_dump()


def test_external_paths_relative_to_experiment(tmp_path, monkeypatch):
    directory = tmp_path / "experiment"
    directory.mkdir()
    content = files("ci_triage").joinpath("configs/pipelines/positive-rules.toml").read_text()
    (directory / "custom.toml").write_text(content)
    suite_path = directory / "suite.toml"
    suite_path.write_text('pipelines = ["./custom.toml"]\n')
    monkeypatch.chdir(tmp_path)
    suite = Suite.read(suite_path)
    selected = suite.experiments(["end_to_end"])[0][2]["pipeline"]
    assert isinstance(selected, ConfiguredPipeline)
    assert selected.source == str(directory / "custom.toml")
    assert selected.config == load_pipeline_config("positive-rules")


def test_isolated_stage_does_not_load_production_definitions(tmp_path):
    smoke = files("ci_triage").joinpath("configs/pipelines/positive-rules.toml")
    assert smoke.is_file()
    suite = Suite.model_validate(
        {
            "tokenizer": {"name": "bytes", "factory": "evaluation.components:CharacterTokenizer"},
            "compressors": [
                {
                    "name": "identity",
                    "factory": "ci_triage.compression.compressors.identity_compressor:IdentityCompressor",
                }
            ],
            "pipelines": [str(tmp_path / "unavailable.toml")],
        }
    )
    specs = suite.experiments(["compression"])[0][2]
    assert suite.build(specs)["tokenizer"].count_tokens("abc") == 3
    with pytest.raises(FileNotFoundError):
        suite.experiments(["end_to_end"])


def test_conflicting_output_names_are_rejected(tmp_path):
    path = tmp_path / "duplicate.toml"
    path.write_text(files("ci_triage").joinpath("configs/pipelines/positive-rules.toml").read_text())
    suite = Suite.model_validate({"pipelines": ["positive-rules", str(path)]})
    with pytest.raises(ValueError, match="Ambiguous experiment names"):
        suite.experiments(["end_to_end"])
