"""Invoke the actual complete pipeline.run(request), not a parallel reimplementation."""

from time import perf_counter

from ci_triage.contracts import TriageResult
from ci_triage.models import Diagnosis
from ci_triage.pipeline import PipelineTrace, TriagePipeline

from .common import Outcome
from .metrics import make_compression_metrics


def evaluate(request, *, pipeline, **_):
    trace = PipelineTrace()
    start = perf_counter()
    result = pipeline.run(request, trace=trace) if isinstance(pipeline, TriagePipeline) else pipeline.run(request)
    elapsed = (perf_counter() - start) * 1000
    return result_outcome(request, result, trace, elapsed)


def result_outcome(request, result, trace=None, elapsed=None):
    original = request.log.splitlines()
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
    details = dict(trace.timings) if trace else {}
    if trace and trace.compressed is not None:
        rendered = trace.compressed.render()
        details.update(
            compression=make_compression_metrics(
                request.log,
                rendered,
                trace.tokenizer.count_tokens(request.log),
                trace.tokenizer.count_tokens(rendered),
                trace.budget,
            ).model_dump(),
            selected_lines=[line.line_number for line in trace.compressed.get_original_lines()],
        )
    return Outcome(
        compressed=trace.compressed if trace else None,
        diagnosis=diagnosis,
        action=result.action,
        result=result,
        details={
            **details,
            "latency_ms": elapsed,
            **({"reported_latency_ms": result.latency_ms} if trace else {}),
            "model": result.model.model_dump(),
            "evidence": [e.model_dump() for e in result.evidence],
            "summary": result.summary,
        },
    )


def main():
    from .runner import main as run

    run()


if __name__ == "__main__":
    main()
