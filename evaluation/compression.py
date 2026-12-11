"""Evaluate compressors without exposing reference annotations to them."""

from time import perf_counter

from ci_triage.metrics import make_compression_metrics
from ci_triage.models import CompressedLog

from .common import Outcome


def evaluate(request, *, compressor, tokenizer, max_tokens, **_):
    start = perf_counter()
    compressed = CompressedLog.model_validate(compressor.compress_log(request.log, tokenizer, max_tokens))
    elapsed = (perf_counter() - start) * 1000
    if compressed.raw_log != request.log:
        raise ValueError("Compressor changed the original log")
    ids = [line.line_number for line in compressed.get_original_lines()]
    if ids != sorted(set(ids)):
        raise ValueError("Selected original line IDs must be unique and ordered")
    rendered = compressed.render()
    metrics = make_compression_metrics(
        request.log, rendered, tokenizer.count_tokens(request.log), tokenizer.count_tokens(rendered), max_tokens
    )
    return Outcome(
        compressed=compressed,
        details={
            "compression": metrics.model_dump(),
            "selected_lines": ids,
            "compression_ms": elapsed,
            "latency_ms": elapsed,
        },
    )


def main():
    from .runner import main as run

    run(default_stage="compression")


if __name__ == "__main__":
    main()
