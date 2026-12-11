"""Evaluate compressor + diagnoser combinations."""

from time import perf_counter

from ci_triage.protocols import compression_settings

from . import compression
from .common import validate_diagnosis


def evaluate(request, *, diagnoser, **components):
    components["tokenizer"], components["max_tokens"] = compression_settings(
        diagnoser, components["tokenizer"], components["max_tokens"]
    )
    outcome = compression.evaluate(request, **components)
    start = perf_counter()
    prediction = diagnoser.classify(outcome.compressed)
    elapsed = (perf_counter() - start) * 1000
    outcome.diagnosis = validate_diagnosis(prediction, outcome.compressed)
    outcome.details["diagnosis_ms"] = elapsed
    outcome.details["latency_ms"] += elapsed
    return outcome


def main():
    from .runner import main as run

    run(default_stage="diagnosis")


if __name__ == "__main__":
    main()
