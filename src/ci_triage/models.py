import re
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, Field

# COMPRESSION

type RawLog = str


class LogLine(BaseModel):
    line_number: int
    content: str


@dataclass(frozen=True, slots=True)
class CompressionRule:
    id: str
    family: str
    weight: float
    pattern: re.Pattern[str]


@dataclass(slots=True)
class CompressionBlock:
    start: int
    end: int
    matched_rules: list[CompressionRule]
    n_tokens: int = 0

    @property
    def relevance(self) -> float:
        return max(
            (rule.weight for rule in self.matched_rules),
            default=0.0,
        )

    @property
    def n_lines(self) -> int:
        return self.end - self.start + 1

    def priority(self, alpha: float = 1.0) -> float:
        return self.relevance / max(1, self.n_tokens) ** alpha


class CompressionMetrics(BaseModel):
    model_config = ConfigDict(frozen=True)
    # Absolute metrics
    raw_tokens: int = Field(ge=0)
    processed_tokens: int = Field(ge=0)
    raw_lines: int = Field(ge=0)
    processed_lines: int = Field(ge=0)
    raw_chars: int = Field(ge=0)
    processed_chars: int = Field(ge=0)

    # Token compression
    compression_ratio: float | None
    token_reduction_rate: float | None
    token_retention_rate: float | None

    # Line compression
    line_reduction_rate: float | None
    line_retention_rate: float | None

    # Character compression
    character_reduction_rate: float | None

    # Token budget
    max_tokens: int = Field(gt=0)
    budget_utilization: float = Field(ge=0)
    remaining_tokens: int
    within_budget: bool


class CompressedLog(BaseModel):
    raw_log: RawLog
    blocks: list[CompressionBlock]
    metrics: CompressionMetrics

    @property
    def text(self) -> list[LogLine]:
        lines = self.raw_log.splitlines()
        indices = {i for block in self.blocks for i in range(block.start, block.end + 1)}
        return [LogLine(line_number=i + 1, content=lines[i]) for i in sorted(indices)]


# DIAGNOSIS


# class Diagnosis(BaseModel):
#     cause: Cause
#     confidence: float = Field(ge=0.0, le=1.0)
#     evidence: list[int] = Field(default_factory=list)
#     rootCause: str | None = None


# DECISION


# TODO: Revisar y expandir
# class CiMetadata(BaseModel):
#     provider: str
#     repository: str
#     branch: str
#     commit_sha: str
#     run_id: str
#     job_name: str
