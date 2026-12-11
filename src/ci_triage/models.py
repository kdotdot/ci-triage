import re
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .contracts import (
    Cause,
)

# COMPRESSION

type RawLog = str


class LogLine(BaseModel):
    line_number: int
    content: str


class ProcessedLog(BaseModel):
    lines: list[LogLine]

    def render(self, start_idx=None, end_idx=None, include_original_line_number=False) -> str:
        if include_original_line_number:
            return "\n".join(f"{line.line_number} {line.content}" for line in self.lines[start_idx:end_idx])
        else:
            return "\n".join(f"{line.content}" for line in self.lines[start_idx:end_idx])

    def render_indices(
        self,
        indices: Iterable[int],
        include_original_line_number: bool = False,
    ) -> str:
        lines = (self.lines[i] for i in indices)

        if include_original_line_number:
            return "\n".join(f"{line.line_number} {line.content}" for line in lines)

        return "\n".join(line.content for line in lines)

    def __len__(self):
        return len(self.lines)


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
        return max((rule.weight for rule in self.matched_rules), default=0.0)

    @property
    def n_lines(self) -> int:
        return self.end - self.start + 1

    def priority(self, alpha: float) -> float:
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
    selected_blocks: list[CompressionBlock]
    processed_log: ProcessedLog

    def selected_indices(self) -> list[int]:
        """Block coordinates are zero-based, inclusive positions in processed_log."""
        indices = set()
        for block in self.selected_blocks:
            if not 0 <= block.start <= block.end < len(self.processed_log):
                raise ValueError("Invalid compression block")
            indices.update(range(block.start, block.end + 1))
        return sorted(indices)

    @property
    def text(self) -> list[LogLine]:
        return [self.processed_log.lines[i] for i in self.selected_indices()]

    def get_original_lines(self) -> list[LogLine]:
        lines = self.raw_log.splitlines()
        selected = self.text
        if any(not 1 <= line.line_number <= len(lines) for line in selected):
            raise ValueError("Invalid original line reference")
        return [LogLine(line_number=line.line_number, content=lines[line.line_number - 1]) for line in selected]

    def render(self) -> str:
        return self.processed_log.render_indices(self.selected_indices(), include_original_line_number=True)

    def get_n_tokens(self, tokenizer) -> int:
        # Block costs overlap and tokenization is not additive.
        return tokenizer.count_tokens(self.render())


# DIAGNOSIS


class Diagnosis(BaseModel):
    model_config = ConfigDict(frozen=True)

    cause: Cause
    confidence: float = Field(ge=0.0, le=1.0, allow_inf_nan=False)
    evidence_lines: list[Annotated[int, Field(ge=1)]] = Field(default_factory=list, max_length=20)
    root_cause: str | None = None

    @field_validator("evidence_lines")
    @classmethod
    def validate_evidence_lines(cls, lines: list[int]) -> list[int]:
        if lines != sorted(set(lines)):
            raise ValueError("Evidence lines must be unique and sorted")
        return lines


# DECISION


# TODO: Revisar y expandir
# class CiMetadata(BaseModel):
#     provider: str
#     repository: str
#     branch: str
#     commit_sha: str
#     run_id: str
#     job_name: str

# Data

# A sample contains exactly the public inference input, not its target.


class Split(StrEnum):
    TRAIN = "train"
    EVAL = "eval"
