from collections.abc import Callable
from dataclasses import dataclass, field
from time import perf_counter

from .contracts import EvidenceLine, ModelInfo, TriageRequest, TriageResult
from .models import CompressedLog
from .protocols import Classifier, Compressor, DecisionPolicy, Tokenizer, compression_settings


@dataclass
class PipelineTrace:
    """Optional per-call observations; never part of the public JSON contract."""

    compressed: CompressedLog | None = None
    tokenizer: Tokenizer | None = None
    budget: int = 0
    timings: dict[str, float] = field(default_factory=dict)
    on_compressed: Callable[[CompressedLog], None] | None = None


class TriagePipeline:
    def __init__(
        self,
        compressor: Compressor,
        classifier: Classifier,
        policy: DecisionPolicy,
        model_info: ModelInfo,
        *,
        tokenizer: Tokenizer,
        max_tokens: int = 4096,
    ) -> None:
        self.compressor = compressor
        self.classifier = classifier
        self.policy = policy
        self.model_info = model_info
        if max_tokens <= 0:
            raise ValueError("max_tokens must be positive")
        self.tokenizer = tokenizer
        self.max_tokens = max_tokens

    # TODO: Break if total time >= 10s.
    def run(self, request: TriageRequest, *, trace: PipelineTrace | None = None) -> TriageResult:
        start = perf_counter()

        tokenizer, budget = compression_settings(self.classifier, self.tokenizer, self.max_tokens)
        compressed = self.compressor.compress_log(
            request.log,
            tokenizer,
            budget,
        )

        compression_end = perf_counter()
        if trace is not None and trace.on_compressed is not None:
            trace.on_compressed(compressed)
        diagnosis = self.classifier.classify(compressed)
        diagnosis_end = perf_counter()
        if not set(diagnosis.evidence_lines) <= {line.line_number for line in compressed.text}:
            raise ValueError("Diagnosis references lines not supplied by the compressor")

        raw_lines = request.log.splitlines()

        if any(not 1 <= n <= len(raw_lines) for n in diagnosis.evidence_lines):
            raise ValueError("Diagnosis contains invalid evidence references")

        decision_start = perf_counter()
        action = self.policy.decide(
            diagnosis,
            head_sha=request.head_sha,
            previous_attempts=request.previous_attempts,
        )

        decision_end = perf_counter()
        if trace is not None:
            trace.compressed, trace.tokenizer, trace.budget = compressed, tokenizer, budget
            trace.timings = {
                "compression_ms": (compression_end - start) * 1000,
                "diagnosis_ms": (diagnosis_end - compression_end) * 1000,
                "decision_ms": (decision_end - decision_start) * 1000,
            }

        evidence = [EvidenceLine(line=n, text=raw_lines[n - 1]) for n in diagnosis.evidence_lines]

        return TriageResult(
            cause=diagnosis.cause,
            action=action,
            confidence=diagnosis.confidence,
            evidence=evidence,
            summary=(diagnosis.root_cause or "Root cause could not be determined.")[:500],
            model=self.model_info,
            latency_ms=(perf_counter() - start) * 1000,
        )
