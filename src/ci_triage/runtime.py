"""Request error boundary shared by local service adapters."""

import logging
from time import perf_counter

from .contracts import Action, Cause, TriageResult

DEFAULT_PIPELINE = "positive-rules"
LOGGER = logging.getLogger(__name__)


def run_safely(pipeline, request) -> TriageResult:
    start = perf_counter()
    try:
        return pipeline.run(request)
    except Exception:
        # A request failure is fail-open. Initialization and validation errors
        # are handled outside this boundary and must not masquerade as diagnoses.
        LOGGER.exception("Triage execution failed; escalating")
        return TriageResult(
            cause=Cause.UNKNOWN,
            action=Action.ESCALATE,
            confidence=0.0,
            evidence=[],
            summary="Triage failed; escalate with the original log.",
            model=pipeline.model_info,
            latency_ms=(perf_counter() - start) * 1000,
        )
