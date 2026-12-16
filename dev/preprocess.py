"""Rule-based log compression with original-line evidence and token metrics."""

from collections.abc import Sequence

from ..metrics import make_compression_metrics
from ..models import CompressedLog, CompressionBlock, CompressionMetrics, CompressionRule, LogLine, RawLog
from ..protocols import Tokenizer

# def render_log_lines(lines: Sequence[LogLine]) -> str:
#     """Use the same numbered representation for token counting and classifier input."""
#     # return "\n".join(f"{line.line_number} {line.content}" for line in lines)
#     # NOTE: No incluye el numero de linea original
#     return "\n".join(f"{line.content}" for line in lines)


# def render_blocks(log: list[LogLine], blocks: Sequence[CompressionBlock]) -> str:
#     indices = {i for block in blocks for i in range(block.start, block.end + 1)}
#     return render_log_lines([log[i] for i in sorted(indices)])


# def select_lines_given_blocks(log: list[LogLine], blocks: Sequence[CompressionBlock]) -> list[LogLine]:
#     indices = {i for block in blocks for i in range(block.start, block.end + 1)}
#     print(f"{indices= } {log= }")
#     exit()
#     return [log[i] for i in sorted(indices)]


# -- DIAGNOSTIC BLOCKS --


def _collect_rules(matches: Sequence[Sequence[CompressionRule]]) -> list[CompressionRule]:
    """Collect unique rules in first-match order."""
    return list({rule.id: rule for line_matches in matches for rule in line_matches}.values())


def build_blocks(
    log: list[LogLine],
    before: int = 3,
    after: int = 8,
    max_block_lines: int = 32,
) -> tuple[list[CompressionBlock], float | None]:
    """Build blocks from normalized lines; start/end are zero-based and inclusive."""
    if before < 0 or after < 0:
        raise ValueError("Invalid context window")
    if max_block_lines < before + after + 1:
        raise ValueError("Block limit smaller than context window")

    matches = [match_diagnostics(line.content) for line in log]
    scores = [max((rule.weight for rule in rules), default=0.0) for rules in matches]
    max_score = max(scores, default=0.0)
    threshold = next((value for value in (0.70, 0.30, 0.20) if max_score >= value), None)
    if threshold is None:
        return [], None

    blocks: list[CompressionBlock] = []
    for i, score in enumerate(scores):
        if score < threshold:
            continue
        start = max(0, i - before)
        end = min(len(log) - 1, i + after)

        # Merge overlapping windows only when the merged block fits the line limit.
        if blocks:
            previous = blocks[-1]
            merged_end = max(previous.end, end)
            if start <= previous.end and merged_end - previous.start + 1 <= max_block_lines:
                previous.end = merged_end
                previous.matched_rules = _collect_rules(matches[previous.start : merged_end + 1])
                continue

        blocks.append(CompressionBlock(start=start, end=end, matched_rules=_collect_rules(matches[start : end + 1])))
    return blocks


def deduplicate_blocks(log: list[LogLine], blocks: list[CompressionBlock]) -> list[CompressionBlock]:
    """Deduplicate by normalized content rather than original line numbers."""
    unique: dict[tuple[str, ...], CompressionBlock] = {}
    for block in blocks:
        signature = tuple(line.content for line in log[block.start : block.end + 1])
        previous = unique.get(signature)
        if previous is None or block.relevance > previous.relevance:
            unique[signature] = block
    return list(unique.values())


def rank_blocks(
    log: list[LogLine],
    blocks: list[CompressionBlock],
    tokenizer: Tokenizer,
    alpha: float = 0.5,
) -> list[CompressionBlock]:
    if not 0 <= alpha <= 1:
        raise ValueError("alpha must be between 0 and 1")
    for block in blocks:
        block.n_tokens = count_tokens(tokenizer, render_log_lines(log[block.start : block.end + 1]))
    return sorted(blocks, key=lambda b: (-b.priority(alpha), -b.relevance, b.n_tokens, b.start))


def select_blocks(
    log: list[LogLine],
    blocks: list[CompressionBlock],
    tokenizer: Tokenizer,
    max_tokens: int = 4096,
) -> list[CompressionBlock]:
    """Greedy selection using the exact cost of the union of selected lines."""
    if max_tokens <= 0:
        raise ValueError("max_tokens must be greater than 0")

    selected: list[CompressionBlock] = []
    selected_indices: set[int] = set()
    for block in blocks:
        candidate_indices = selected_indices.union(range(block.start, block.end + 1))
        if candidate_indices == selected_indices:
            continue
        candidate = render_log_lines([log[i] for i in sorted(candidate_indices)])
        if count_tokens(tokenizer, candidate) <= max_tokens:
            selected.append(block)
            selected_indices = candidate_indices
    return selected


# -- MAIN PREPROCESS FUNCTION --


def preprocess_log(log: RawLog, tokenizer: Tokenizer, max_tokens: int = 4096) -> CompressedLog:
    if max_tokens <= 0:
        raise ValueError("max_tokens must be greater than 0")

    # Match the line-splitting convention in CompressedLog.text.
    original_lines: list[LogLine] = index_log(log.splitlines())
    print(f"{original_lines= }")
    normalized_lines: list[LogLine] = normalize(original_lines)
    print(f"{normalized_lines= }")

    blocks = build_blocks(normalized_lines)
    print(f"{blocks= }")
    if blocks:
        blocks = deduplicate_blocks(normalized_lines, blocks)
        blocks = rank_blocks(original_lines, blocks, tokenizer)
        blocks = select_blocks(original_lines, blocks, tokenizer, max_tokens)
    if not blocks:
        blocks = positional_fallback(original_lines, tokenizer, max_tokens, normalized_log=normalized_lines)

    # Metrics describe the exact numbered text rendered from CompressedLog.text.
    selected_lines = select_lines_given_blocks(normalized_lines, blocks)
    processed_log = render_log_lines(selected_lines)
    raw_tokens = count_tokens(tokenizer, log)
    processed_tokens = count_tokens(tokenizer, processed_log)
    metrics = make_compression_metrics(log, processed_log, raw_tokens, processed_tokens, max_tokens)

    return CompressedLog(raw_log=log, blocks=blocks, metrics=metrics, processed_log=selected_lines)


class RuleBasedCompressor:
    """Concrete implementation of the Compressor protocol."""

    def __init__(self, tokenizer: Tokenizer) -> None:
        self.tokenizer = tokenizer

    def compress_log(self, log: RawLog, max_tokens: int = 4096) -> tuple[CompressedLog, CompressionMetrics]:
        return preprocess_log(log, self.tokenizer, max_tokens)


if __name__ == "__main__":
    import json
    from itertools import islice
    from pathlib import Path

    from transformers import AutoTokenizer

    from ..paths import DATASETS_DIR, MODELS_DIR

    model_path = Path(MODELS_DIR / "Qwen/Qwen3-1.7B")
    tokenizer = AutoTokenizer.from_pretrained(model_path, local_files_only=True, use_fast=True)
    dev_manifest_path = Path(DATASETS_DIR / "failed_gh_ci/splits/train_manifest.jsonl")

    with dev_manifest_path.open(encoding="utf-8") as manifest:
        for row in islice(manifest, 10):
            data = json.loads(row)
            path = DATASETS_DIR / data["rawPath"]
            print(f"\n\n{path=}")
            with path.open(encoding="utf-8", newline="") as source:
                log = source.read()
            result = preprocess_log(log, tokenizer)
            print(result.processed_log)
            print(result.metrics.model_dump_json(indent=4))
            break
