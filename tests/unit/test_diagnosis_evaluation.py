import json
import sys
from pathlib import Path

import pytest

from ci_triage.loader import Dataloader
from ci_triage.models import Split
from evaluation.config import STAGES, Suite
from evaluation.runner import evaluate_suite, main


@pytest.fixture
def dataset(tmp_path: Path) -> Path:
    root = tmp_path / "renamed-snapshot"
    for subdir in ("logs", "annotations", "splits"):
        (root / subdir).mkdir(parents=True)
    for split, count in (("train", 8), ("eval", 1)):
        rows = []
        for i in range(count):
            sid = f"{split}-{i}"
            cause = "type" if i % 2 == 0 else "build"
            diagnostic = "error TS2322: incompatible types" if cause == "type" else "npm ERR! code ERESOLVE"
            (root / "logs" / f"{sid}.txt").write_bytes(f"setup\r\n{diagnostic}\r\n".encode())
            record = {
                "schemaVersion": "1.0",
                "sampleId": sid,
                "annotation": {
                    "cause": cause,
                    "action": "escalate",
                    "rootCause": diagnostic,
                    "evidenceLines": [2],
                },
                "createdAt": "2026-12-11T00:00:00Z",
                "modelName": None,
                "promptVersion": None,
                "reviewStatus": "verified",
            }
            (root / "annotations" / f"{sid}.json").write_text(json.dumps(record))
            rows.append(
                {
                    "id": sid,
                    "repo": "owner/repo",
                    "ciProvider": "github-actions",
                    "headSha": sid,
                    "jobName": "check",
                    "rawPath": f"failed_gh_ci/logs/{sid}.txt",
                    "annotationPath": f"failed_gh_ci/annotations/{sid}.json",
                    "familyId": f"family-{sid}",
                }
            )
        (root / "splits" / f"{split}_manifest.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
    return root


CONFIG = Path(__file__).resolve().parents[2] / "evaluation/configs/smoke.toml"


@pytest.mark.parametrize("config_path", sorted(CONFIG.parent.glob("*.toml")), ids=lambda path: path.name)
def test_example_configurations_define_valid_experiments(config_path):
    suite = Suite.read(config_path)
    stages = STAGES if suite.compressors else ["end_to_end"]
    experiments = suite.experiments(stages)
    assert {stage for stage, _, _ in experiments} == set(stages)
    for _, _, components in experiments:
        assert suite.dependencies(components)


def run_suite(dataset, output, **kwargs):
    return evaluate_suite(
        Suite.read(CONFIG),
        loader=Dataloader(dataset, assume_first_triage=True),
        split=Split.TRAIN,
        output=output,
        config_path=CONFIG,
        **kwargs,
    )


def test_all_stages_and_reproducibility(dataset, tmp_path):
    first, second = tmp_path / "first", tmp_path / "second"
    results = run_suite(dataset, first)
    assert len(results) == 14  # 3 compressors + 3 diagnoses + 6 decisions + 2 complete pipelines.
    assert all(r["samples"] == 8 and r["failed"] == 0 for r in results)
    run_suite(dataset, second)
    a, b = [json.loads((p / "run.json").read_text()) for p in (first, second)]
    assert a["status"] == "completed"
    assert a["dataset_fingerprint"] == b["dataset_fingerprint"]
    assert a["reproducibility"]["source_hashes"] == b["reproducibility"]["source_hashes"]
    for path in first.glob("*/*/predictions.jsonl"):
        left = [json.loads(line) for line in path.read_text().splitlines()]
        right = [json.loads(line) for line in (second / path.relative_to(first)).read_text().splitlines()]

        def stable(rows):
            return [{k: v for k, v in row.items() if not k.endswith("_ms")} for row in rows]

        assert stable(left) == stable(right)
    metrics = json.loads((first / "diagnosis/identity--rules/metrics.json").read_text())
    assert metrics["all"]["diagnosis"]["accuracy"] == 1
    assert metrics["all"]["compression"]["evidence_recall"] == 1
    assert metrics["human_reviewed"]["samples"] == 8
    decisions = json.loads((first / "decision/identity--rules--always-escalate/metrics.json").read_text())
    assert decisions["all"]["decision"]["cost_min_per_100_eur"] == 120
    for pipeline, compressor in (("identity-rules", "identity"), ("positive-rules", "positive-rules")):
        outputs = []
        for directory in (f"end_to_end/{pipeline}", f"decision/{compressor}--rules--rules"):
            outputs.append(
                [json.loads(line) for line in (first / directory / "predictions.jsonl").read_text().splitlines()]
            )
        for complete, staged in zip(*outputs, strict=True):
            for key in ("predicted_cause", "predicted_action", "predicted_evidence"):
                assert complete[key] == staged[key]
            assert complete["evidence"][0]["line"] == 2
    with pytest.raises(FileExistsError):
        run_suite(dataset, first)


def test_selection_and_split_isolation(dataset, tmp_path):
    results = run_suite(dataset, tmp_path / "subset", stages=["diagnosis"], sample_ids=["train-0"])
    assert all(row["samples"] == 1 for row in results)
    with pytest.raises(ValueError, match="not present"):
        run_suite(dataset, tmp_path / "wrong", stages=["diagnosis"], sample_ids=["eval-0"])
    assert json.loads((tmp_path / "wrong/run.json").read_text())["status"] == "failed"
    with pytest.raises(ValueError, match="unique"):
        run_suite(dataset, tmp_path / "duplicate", sample_ids=["train-0", "train-0"])


class BrokenCompressor:
    def compress_log(self, *args):
        raise RuntimeError("Intentional failure")


def test_errors_are_preserved_and_cli_is_nonzero(dataset, tmp_path, monkeypatch):
    suite = Suite.read(CONFIG)
    suite.compressors[0].factory = f"{__name__}:BrokenCompressor"
    output = tmp_path / "errors"
    rows = evaluate_suite(
        suite,
        loader=Dataloader(dataset, assume_first_triage=True),
        split=Split.TRAIN,
        output=output,
        config_path=CONFIG,
        stages=["compression"],
    )
    assert rows[0]["failed"] == 8
    assert rows[1]["failed"] == 0
    report = json.loads((output / "compression/identity/metrics.json").read_text())
    assert report["all"]["successful"] == 0
    assert report["all"]["error_rate"] == 1
    assert report["all"]["diagnosis"] == {"samples": 0}
    assert json.loads((output / "run.json").read_text())["status"] == "completed_with_errors"
    monkeypatch.setattr(Suite, "read", lambda _: suite)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "runner",
            "--config",
            str(CONFIG),
            "--dataset-dir",
            str(dataset),
            "--output",
            str(tmp_path / "cli"),
            "--split",
            "train",
            "--stage",
            "compression",
            "--assume-first-triage",
        ],
    )
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 2


def test_configuration_checks_references():
    from pydantic import ValidationError

    data = Suite.read(CONFIG).model_dump()
    data["pipelines"][0]["compressor"] = "missing"
    with pytest.raises(ValidationError, match="Unknown compressor"):
        Suite.model_validate(data)


def test_isolated_stage_does_not_import_unused_components(dataset, tmp_path):
    suite = Suite.read(CONFIG)
    suite.diagnosers[0].factory = "not_installed:Diagnoser"
    suite.diagnosers[0].artifacts = ["not-downloaded-weights"]
    results = evaluate_suite(
        suite,
        loader=Dataloader(dataset, assume_first_triage=True),
        split=Split.TRAIN,
        output=tmp_path / "isolated",
        config_path=CONFIG,
        stages=["compression"],
        experiments=["compression/identity"],
    )
    assert len(results) == 1 and results[0]["failed"] == 0
    with pytest.raises(ValueError, match="Empty experiment"):
        run_suite(dataset, tmp_path / "empty", experiments=[])


def test_changed_history_is_not_silently_compared(dataset, tmp_path):
    visits = {}

    def history(sid):
        visits[sid] = visits.get(sid, 0) + 1
        return [] if visits[sid] == 1 else [{"headSha": sid, "cause": "infra", "action": "retry"}]

    with pytest.raises(ValueError, match="Dataset/history changed"):
        evaluate_suite(
            Suite.read(CONFIG),
            loader=Dataloader(dataset, history_provider=history),
            split=Split.TRAIN,
            output=tmp_path / "changed",
            config_path=CONFIG,
            stages=["compression"],
        )
    assert json.loads((tmp_path / "changed/run.json").read_text())["status"] == "failed"


class RandomDiagnoser:
    def classify(self, compressed):
        import random

        import numpy as np

        from ci_triage.models import Diagnosis

        return Diagnosis(cause=random.choice(["type", "build", "unknown"]), confidence=float(np.random.random()))


def test_stochastic_plugins_share_stable_sample_seeds(dataset, tmp_path):
    suite = Suite.read(CONFIG)
    suite.diagnosers[0].factory = f"{__name__}:RandomDiagnoser"
    suite.diagnosers[0].kwargs = {}
    predictions = []
    for i in range(2):
        suite.compressors.reverse()
        output = tmp_path / f"seeded-{i}"
        evaluate_suite(
            suite,
            loader=Dataloader(dataset, assume_first_triage=True),
            split=Split.TRAIN,
            output=output,
            config_path=CONFIG,
            stages=["diagnosis"],
        )
        rows = [
            json.loads(line)
            for line in (output / "diagnosis/identity--rules/predictions.jsonl").read_text().splitlines()
        ]
        predictions.append([(r["sampleId"], r["seed"], r["predicted_cause"], r["confidence"]) for r in rows])
    assert predictions[0] == predictions[1]
    assert len({r[1] for r in predictions[0]}) == 8


class StandalonePipeline:
    def __init__(self, confidence):
        self.confidence = confidence

    def run(self, request):
        return {
            "cause": "unknown",
            "action": "escalate",
            "confidence": self.confidence,
            "evidence": [],
            "summary": "Independent pipeline",
            "model": {"name": "independent", "version": "1"},
            "latencyMs": 0,
        }


def test_standalone_pipeline_needs_no_external_components(dataset, tmp_path):
    suite = Suite.model_validate(
        {
            "pipelines": [
                {
                    "name": "standalone",
                    "factory": f"{__name__}:StandalonePipeline",
                    "kwargs": {"confidence": 0.25},
                }
            ]
        }
    )
    result = evaluate_suite(
        suite,
        loader=Dataloader(dataset, assume_first_triage=True),
        split=Split.TRAIN,
        output=tmp_path / "standalone",
        config_path=CONFIG,
        stages=["end_to_end"],
    )
    assert len(result) == 1 and result[0]["failed"] == 0
    rows = (tmp_path / "standalone/end_to_end/standalone/predictions.jsonl").read_text().splitlines()
    assert all(json.loads(row)["confidence"] == 0.25 for row in rows)
