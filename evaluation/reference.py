"""Import an explicitly supplied frontier reference; no remote calls during evaluation."""

import json

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ci_triage.contracts import ModelInfo, TriageResult

from .metrics import CompressionMetrics
from .storage import file_hash, read_predictions


class ReferencePrediction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sampleId: str
    request_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    result: TriageResult


class FrontierReference(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model: ModelInfo
    prompt_version: str = Field(min_length=1)
    samples: list[ReferencePrediction] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_samples(self):
        ids = [sample.sampleId for sample in self.samples]
        if len(set(ids)) != len(ids):
            raise ValueError("Duplicate frontier sample IDs")
        if any(sample.result.model != self.model for sample in self.samples):
            raise ValueError("Frontier result model differs from declared model")
        return self

    def select(self, identities):
        hashes = {row["sampleId"]: row["request_sha256"] for row in identities}
        selected = {sample.sampleId: sample for sample in self.samples if sample.sampleId in hashes}
        if not selected:
            raise ValueError("Frontier reference has no samples in the selected dataset")
        if any(sample.request_sha256 != hashes[sid] for sid, sample in selected.items()):
            raise ValueError("Frontier reference request hash mismatch")
        return selected


VARIANTS = {
    "identity-frontier": "identity",
    "head-tail-frontier": "head-tail",
    "positive-frontier": "positive-rules",
}


class FrontierUsage(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)
    prompt_tokens: int | None = Field(default=None, ge=0)
    completion_tokens: int | None = Field(default=None, ge=0)
    cost: float | None = Field(default=None, ge=0)


class SavedPrediction(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    experiment: str
    sampleId: str
    request_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    payload_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    compression: CompressionMetrics
    selected_lines: list[int]
    compression_ms: float = Field(ge=0)
    remote_ms: float | None = Field(default=None, ge=0)
    provider: str | None = None
    response_model: str | None = None
    usage: FrontierUsage = Field(default_factory=FrontierUsage)
    result: TriageResult | None = None
    error_type: str | None = None

    @model_validator(mode="after")
    def check_result(self):
        if (self.result is None) == (self.error_type is None):
            raise ValueError("Expected exactly one frontier result or error")
        if self.result:
            if self.result.model.name != self.response_model:
                raise ValueError("Inconsistent frontier model")
            lines = [e.line for e in self.result.evidence]
            if lines != sorted(set(lines)) or not set(lines).issubset(self.selected_lines):
                raise ValueError("Evidence must refer to visible lines in ascending order")
        return self

    def details(self):
        return self.model_dump(
            mode="json", exclude={"experiment", "sampleId", "request_sha256", "result", "error_type"}
        )


def read_frontier(directory, split, identities):
    """Only import complete, checksummed runs with the same original requests."""
    manifest = json.loads((directory / "run.json").read_text())
    signature = manifest["signature"]
    if signature["split"] != split.value or signature["variants"] != VARIANTS:
        raise ValueError("Incompatible frontier split or variants")
    path = directory / "predictions.jsonl"
    if not manifest.get("completed") or file_hash(path) != manifest["predictions_sha256"]:
        raise ValueError("Incomplete or changed frontier predictions")
    hashes = {i["sampleId"]: i["request_sha256"] for i in identities}
    references = {name: {} for name in VARIANTS}
    for row in read_predictions(path):
        item = SavedPrediction.model_validate(row)
        name, sid = item.experiment, item.sampleId
        if name not in references or sid in references[name]:
            raise ValueError("Unknown or duplicate frontier prediction")
        if signature["requests"].get(sid) != item.request_sha256:
            raise ValueError("Frontier prediction request hash mismatch")
        references[name][sid] = item
    for name, samples in references.items():
        if samples.keys() != signature["requests"].keys():
            raise ValueError(f"Missing frontier samples for {name}")
        references[name] = {sid: sample for sid, sample in samples.items() if sid in hashes}
    common = references["identity-frontier"]
    if not common or any(hashes[sid] != item.request_sha256 for sid, item in common.items()):
        raise ValueError("Frontier reference request hash mismatch or empty selection")
    return references, manifest
