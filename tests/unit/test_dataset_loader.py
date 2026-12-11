import json
from pathlib import Path

import pytest

from ci_triage.contracts import AnnotationRecord, PreviousAttempt, TriageRequest
from ci_triage.loader import Dataloader
from ci_triage.models import Split


@pytest.fixture
def dataset(tmp_path: Path) -> Path:
    root = tmp_path / "snapshot"
    for subdir in ("logs", "annotations", "splits"):
        (root / subdir).mkdir(parents=True)
    for split in ("train", "eval"):
        sample_id = f"owner/repo:{split}"
        (root / "logs" / f"{split}.txt").write_bytes(b"first\r\nerror\r\n")
        annotation = {
            "schemaVersion": "1.0",
            "sampleId": sample_id,
            "annotation": {
                "cause": "build",
                "action": "escalate",
                "rootCause": "Missing dependency",
                "evidenceLines": [2],
            },
            "createdAt": "2026-12-08T17:25:51Z",
            "modelName": None,
            "promptVersion": None,
            "reviewStatus": "verified",
        }
        (root / "annotations" / f"{split}.json").write_text(json.dumps(annotation))
        row = {
            "id": sample_id,
            "repo": "owner/repo",
            "ciProvider": "github-actions",
            "headSha": "abc",
            "jobName": "build",
            "rawPath": f"failed_gh_ci/logs/{split}.txt",
            "annotationPath": f"failed_gh_ci/annotations/{split}.json",
            "familyId": "not-an-input",
            "retryHistory": {"matchingJobPassedLater": True},
        }
        (root / "splits" / f"{split}_manifest.jsonl").write_text(json.dumps(row) + "\n")
    return root


def test_exact_request_fields_and_separate_target(dataset):
    loader = Dataloader(dataset, assume_first_triage=True)
    sample, record = loader.load_samples(Split.TRAIN)[0]
    assert type(sample) is TriageRequest
    assert isinstance(record, AnnotationRecord)
    assert set(sample.model_dump(by_alias=True)) == {
        "repo",
        "ciProvider",
        "headSha",
        "jobName",
        "log",
        "previousAttempts",
    }
    assert sample.model_dump(by_alias=True)["previousAttempts"] == []
    assert record.annotation.cause == "build"
    assert sample.log == "first\r\nerror\r\n"


def test_split_isolation(dataset):
    loader = Dataloader(dataset, assume_first_triage=True)
    assert [r.sampleId for _, r in loader.iter_samples(Split.EVAL)] == ["owner/repo:eval"]
    with pytest.raises(KeyError):
        loader.load_sample("owner/repo:eval", Split.TRAIN)


def test_history_must_be_explicit(dataset):
    with pytest.raises(ValueError):
        Dataloader(dataset)
    with pytest.raises(ValueError):
        Dataloader(dataset, assume_first_triage=True, history_provider=lambda _: [])


def test_trusted_history_provider(dataset):
    attempt = PreviousAttempt.model_validate({"headSha": "abc", "cause": "infra", "action": "retry"})
    loader = Dataloader(dataset, history_provider=lambda _: [attempt])
    sample, _ = loader.load_sample("owner/repo:train", Split.TRAIN)
    assert sample.model_dump(by_alias=True)["previousAttempts"][0]["action"] == "retry"


@pytest.mark.parametrize(
    "field,value",
    [
        ("sampleId", "different"),
        ("reviewStatus", "rejected"),
        ("annotation", {"cause": "build", "action": "escalate", "rootCause": None, "evidenceLines": [3]}),
    ],
)
def test_bad_annotation(dataset, field, value):
    path = dataset / "annotations/train.json"
    data = json.loads(path.read_text())
    data[field] = value
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="Cannot load sample"):
        Dataloader(dataset, assume_first_triage=True).load_samples(Split.TRAIN)


def test_invalid_path(dataset):
    path = dataset / "splits/train_manifest.jsonl"
    row = json.loads(path.read_text())
    row["rawPath"] = "failed_gh_ci/logs/../../outside.txt"
    path.write_text(json.dumps(row))
    with pytest.raises(ValueError, match="Invalid logs path"):
        Dataloader(dataset, assume_first_triage=True).load_samples(Split.TRAIN)


def test_duplicate_id(dataset):
    path = dataset / "splits/train_manifest.jsonl"
    path.write_text(path.read_text() * 2)
    with pytest.raises(ValueError, match="Duplicate sample ID"):
        Dataloader(dataset, assume_first_triage=True).load_samples(Split.TRAIN)
