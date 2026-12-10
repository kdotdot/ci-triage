from collections.abc import Sequence
from typing import override

from ..contracts import Action, Cause, PreviousAttempt
from ..models import Diagnosis
from ..protocols import DecisionPolicy


class RuleBasedDecisionPolicy(DecisionPolicy):
    def __init__(
        self,
        min_confidence: float = 0.80,
        retry_confidence: float = 0.95,
        max_retries: int = 1,
    ) -> None:
        if not 0 <= min_confidence <= retry_confidence <= 1:
            raise ValueError("Invalid confidence thresholds")

        if max_retries < 0:
            raise ValueError("max_retries must be non-negative")

        self.min_confidence = min_confidence
        self.retry_confidence = retry_confidence
        self.max_retries = max_retries

    @override
    def decide(
        self,
        diagnosis: Diagnosis,
        head_sha: str,
        previous_attempts: Sequence[PreviousAttempt],
    ) -> Action:
        if diagnosis.confidence < self.min_confidence:
            return Action.ESCALATE

        if not diagnosis.evidence_lines:
            return Action.ESCALATE

        if diagnosis.cause == Cause.FLAKY:
            retries = sum(
                attempt.action == Action.RETRY and attempt.head_sha == head_sha for attempt in previous_attempts
            )

            if diagnosis.confidence >= self.retry_confidence and diagnosis.root_cause and retries < self.max_retries:
                return Action.RETRY

        if diagnosis.cause == Cause.LINT:
            return Action.LOCAL_FIX

        return Action.ESCALATE
