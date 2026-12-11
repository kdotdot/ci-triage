"""Invoke the actual complete pipeline.run(request), not a parallel reimplementation."""

from time import perf_counter

from ci_triage.contracts import TriageResult
from ci_triage.models import Diagnosis

from .common import Outcome


def evaluate(request, *, pipeline, **_):
    original = request.log.splitlines()
    start = perf_counter()
    result = pipeline.run(request)
    elapsed = (perf_counter() - start) * 1000
    result = TriageResult.model_validate(result)
    for evidence in result.evidence:
        if not 1 <= evidence.line <= len(original) or original[evidence.line - 1] != evidence.text:
            raise ValueError("Pipeline evidence is not literal original text")
    diagnosis = Diagnosis(
        cause=result.cause,
        confidence=result.confidence,
        evidence_lines=[e.line for e in result.evidence],
        root_cause=result.summary,
    )
    return Outcome(
        diagnosis=diagnosis,
        action=result.action,
        result=result,
        details={
            "latency_ms": elapsed,
            "reported_latency_ms": result.latency_ms,
            "model": result.model.model_dump(),
            "evidence": [e.model_dump() for e in result.evidence],
            "summary": result.summary,
        },
    )


def main():
    from .runner import main as run

    run(default_stage="end_to_end")


if __name__ == "__main__":
    main()
