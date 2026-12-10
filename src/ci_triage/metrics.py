from .models import CompressionMetrics


def ratio(a: int, b: int) -> float | None:
    return a / b if b else None


def reduction(original: int, processed: int) -> float | None:
    return 1.0 - processed / original if original else None


def make_compression_metrics(
    raw_log: str,
    processed_log: str,
    raw_tokens: int,
    processed_tokens: int,
    max_tokens: int = 4096,
) -> CompressionMetrics:
    if max_tokens <= 0:
        raise ValueError("max_tokens must be greater than 0")

    raw_lines = raw_log.count("\n") + int(bool(raw_log) and not raw_log.endswith("\n"))
    processed_lines = processed_log.count("\n") + int(bool(processed_log) and not processed_log.endswith("\n"))

    raw_chars = len(raw_log)
    processed_chars = len(processed_log)

    return CompressionMetrics(
        raw_tokens=raw_tokens,
        processed_tokens=processed_tokens,
        raw_lines=raw_lines,
        processed_lines=processed_lines,
        raw_chars=raw_chars,
        processed_chars=processed_chars,
        compression_ratio=ratio(raw_tokens, processed_tokens),
        token_reduction_rate=reduction(raw_tokens, processed_tokens),
        token_retention_rate=ratio(processed_tokens, raw_tokens),
        line_reduction_rate=reduction(raw_lines, processed_lines),
        line_retention_rate=ratio(processed_lines, raw_lines),
        character_reduction_rate=reduction(raw_chars, processed_chars),
        max_tokens=max_tokens,
        budget_utilization=processed_tokens / max_tokens,
        remaining_tokens=max_tokens - processed_tokens,
        within_budget=processed_tokens <= max_tokens,
    )
