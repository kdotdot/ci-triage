import json
import sys
from pathlib import Path

import pytest

from evaluation.diagnosis import main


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


def run_cli(monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["diagnosis", *map(str, args)])
    main()


def test_internal_split_and_evaluation_use_loader(dataset, tmp_path, monkeypatch):
    partitions = tmp_path / "partitions"
    run_cli(
        monkeypatch,
        "split",
        "--manifest",
        dataset / "splits/train_manifest.jsonl",
        "--dataset-dir",
        dataset,
        "--group-field",
        "familyId",
        "--output",
        partitions,
    )
    report = json.loads((partitions / "split_report.json").read_text())
    assert report["total"]["samples"] == 8
    assert report["group_overlap"] == 0
    assert report["dev"]["samples"] + report["eval"]["samples"] == 8

    manifest = partitions / "diagnosis_eval.jsonl"
    samples = [json.loads(line) for line in manifest.read_text().splitlines()]
    # Cached targets and paths must not override the frozen dataset's records.
    for sample in samples:
        sample.update(rawPath="missing.txt", annotation={}, reviewStatus="unreviewed")
    manifest.write_text("".join(json.dumps(sample) + "\n" for sample in samples))
    output = tmp_path / "results"
    run_cli(monkeypatch, "evaluate", "--manifest", manifest, "--dataset-dir", dataset, "--output", output)
    metrics = json.loads((output / "metrics.json").read_text())
    assert metrics["split"] == "train"
    assert metrics["all"]["samples"] == len(samples)
    assert metrics["all"]["accuracy"] == 1
    assert metrics["all"]["evidence_f1"] == 1
    assert metrics["human_reviewed"]["samples"] == len(samples)
    assert metrics["unreviewed"]["samples"] == 0
    predictions = [json.loads(line) for line in (output / "predictions.jsonl").read_text().splitlines()]
    assert [row["sampleId"] for row in predictions] == [sample["sampleId"] for sample in samples]
    assert all(row["predicted_evidence"] == [2] for row in predictions)


def test_evaluation_requires_explicit_final_split(dataset, tmp_path, monkeypatch):
    manifest = tmp_path / "selection.jsonl"
    manifest.write_text(json.dumps({"sampleId": "eval-0", "group": "family-eval-0"}) + "\n")
    output = tmp_path / "results"
    args = ("evaluate", "--manifest", manifest, "--dataset-dir", dataset, "--output", output)
    with pytest.raises(KeyError):
        run_cli(monkeypatch, *args)
    assert not output.exists()
    run_cli(monkeypatch, *args, "--split", "eval")
    assert json.loads((output / "metrics.json").read_text())["split"] == "eval"


def test_internal_split_cannot_load_final_eval(dataset, tmp_path, monkeypatch):
    output = tmp_path / "partitions"
    with pytest.raises(KeyError):
        run_cli(
            monkeypatch,
            "split",
            "--manifest",
            dataset / "splits/eval_manifest.jsonl",
            "--dataset-dir",
            dataset,
            "--group-field",
            "familyId",
            "--output",
            output,
        )
    assert not output.exists()


def test_duplicate_evaluation_samples_are_rejected(dataset, tmp_path, monkeypatch):
    manifest = tmp_path / "selection.jsonl"
    manifest.write_text((json.dumps({"sampleId": "train-0", "group": "family-train-0"}) + "\n") * 2)
    output = tmp_path / "results"
    with pytest.raises(ValueError, match="Duplicate sample ID"):
        run_cli(monkeypatch, "evaluate", "--manifest", manifest, "--dataset-dir", dataset, "--output", output)
    assert not output.exists()
