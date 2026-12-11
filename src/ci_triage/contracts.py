from datetime import datetime
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictStr, field_validator

# V---------- ENUNCIADO  ----------V


class Cause(StrEnum):
    FLAKY = "flaky"
    LINT = "lint"
    TYPE = "type"
    TEST = "test"
    BUILD = "build"
    INFRA = "infra"
    UNKNOWN = "unknown"


class Action(StrEnum):
    RETRY = "retry"
    LOCAL_FIX = "local-fix"
    ESCALATE = "escalate"
    NEEDS_HUMAN = "needs-human"


class ContractModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        populate_by_name=True,
    )


class PreviousAttempt(ContractModel):
    head_sha: StrictStr = Field(alias="headSha")
    cause: Cause
    action: Action


class TriageRequest(ContractModel):
    repo: StrictStr
    ci_provider: Literal["github-actions"] = Field(alias="ciProvider")
    head_sha: StrictStr = Field(alias="headSha")
    job_name: StrictStr = Field(alias="jobName")
    log: StrictStr
    previous_attempts: list[PreviousAttempt] = Field(alias="previousAttempts")


class EvidenceLine(ContractModel):
    line: Annotated[StrictInt, Field(ge=1)]
    text: StrictStr


class ModelInfo(ContractModel):
    name: StrictStr
    version: StrictStr


class TriageResult(ContractModel):
    cause: Cause
    action: Action
    confidence: Annotated[float, Field(strict=True, ge=0, le=1, allow_inf_nan=False)]
    evidence: Annotated[list[EvidenceLine], Field(max_length=20)]
    summary: Annotated[StrictStr, Field(max_length=500)]
    model: ModelInfo
    latency_ms: Annotated[float, Field(strict=True, ge=0, allow_inf_nan=False)] = Field(alias="latencyMs")


# ^---------- ENUNCIADO  ----------^


class ReviewStatus(StrEnum):
    UNREVIEWED = "unreviewed"
    VERIFIED = "verified"
    CORRECTED = "corrected"
    REJECTED = "rejected"


class FailureAnnotation(BaseModel):
    cause: Cause
    action: Action
    rootCause: str | None
    evidenceLines: list[int] = Field(max_length=20)

    @field_validator("evidenceLines")
    @classmethod
    def validate_evidence_lines(cls, lines: list[int]) -> list[int]:
        if any(line < 1 for line in lines):
            raise ValueError("Line numbers must be positive")

        if lines != sorted(set(lines)):
            raise ValueError("Lines must be unique and sorted")

        return lines


class AnnotationRecord(BaseModel):
    schemaVersion: str
    sampleId: str
    annotation: FailureAnnotation
    createdAt: datetime
    modelName: str | None
    promptVersion: str | None
    reviewStatus: ReviewStatus
