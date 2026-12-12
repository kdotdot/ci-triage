"""Import an explicitly supplied frontier reference; no remote calls during evaluation."""

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ci_triage.contracts import ModelInfo, TriageResult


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
