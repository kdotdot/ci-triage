from collections.abc import Sequence
from typing import override

from ...models import CompressedLog, CompressionBlock, CompressionRule, ProcessedLog, RawLog
from ...protocols import Tokenizer
from ..matcher import match_diagnostics
from .base_compressor import BaseCompressor


def _collect_rules(matches: Sequence[Sequence[CompressionRule]]) -> list[CompressionRule]:
    """Collect unique rules in first-match order."""
    return list({rule.id: rule for line_matches in matches for rule in line_matches}.values())


class PositiveRuleCompressor(BaseCompressor):
    def _build_blocks(
        self,
        log: ProcessedLog,
        before: int = 3,
        after: int = 8,
        max_block_lines: int = 32,
    ) -> list[CompressionBlock]:
        """Build blocks from normalized lines; start/end are zero-based and inclusive."""
        if before < 0 or after < 0:
            raise ValueError("Invalid context window")
        if max_block_lines < before + after + 1:
            raise ValueError("Block limit smaller than context window")

        matches = [match_diagnostics(line.content) for line in log.lines]
        scores = [max((rule.weight for rule in rules), default=0.0) for rules in matches]
        max_score = max(scores, default=0.0)
        threshold = next((value for value in (0.70, 0.30, 0.20) if max_score >= value), None)
        if threshold is None:
            return []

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

            blocks.append(
                CompressionBlock(start=start, end=end, matched_rules=_collect_rules(matches[start : end + 1]))
            )
        return blocks

    def _deduplicate_blocks(self, log: ProcessedLog, blocks: list[CompressionBlock]) -> list[CompressionBlock]:
        """Deduplicate blocks by content, ignoring original line numbers."""
        unique: dict[str, CompressionBlock] = {}

        for block in blocks:
            signature = log.render(block.start, block.end + 1)
            previous = unique.get(signature)

            if previous is None or block.relevance > previous.relevance:
                unique[signature] = block

        return list(unique.values())

    def _rank_blocks(
        self,
        log: ProcessedLog,
        blocks: list[CompressionBlock],
        tokenizer: Tokenizer,
        alpha: float = 0.5,
    ) -> list[CompressionBlock]:
        if not 0 <= alpha <= 1:
            raise ValueError("alpha must be between 0 and 1")

        for block in blocks:
            text = log.render(block.start, block.end + 1, include_original_line_number=True)
            block.n_tokens = tokenizer.count_tokens(text)

        return sorted(blocks, key=lambda b: (-b.priority(alpha), -b.relevance, b.n_tokens, b.start))

    def _select_blocks(
        self,
        log: ProcessedLog,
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

            candidate = log.render_indices(sorted(candidate_indices), include_original_line_number=True)

            cost = block.n_tokens if not selected_indices and block.n_tokens else tokenizer.count_tokens(candidate)
            if cost <= max_tokens:
                selected.append(block)
                selected_indices = candidate_indices
                continue

            # Context is optional. Rescue fitting diagnostic lines before giving up.
            anchors = []
            for index in range(block.start, block.end + 1):
                rules = match_diagnostics(log.lines[index].content)
                strength = max((rule.weight for rule in rules), default=0.0)
                if strength >= min(0.70, block.relevance) and rules:
                    anchors.append((index, strength, rules))
            for index, _, rules in sorted(anchors, key=lambda anchor: (-anchor[1], anchor[0])):
                if index in selected_indices:
                    continue
                candidate_indices = selected_indices | {index}
                candidate = log.render_indices(sorted(candidate_indices), include_original_line_number=True)
                if tokenizer.count_tokens(candidate) <= max_tokens:
                    selected.append(CompressionBlock(start=index, end=index, matched_rules=list(rules)))
                    selected_indices = candidate_indices

        return selected

    @override
    def compress_log(self, log: RawLog, tokenizer: Tokenizer, max_tokens: int) -> CompressedLog:
        if max_tokens <= 0:
            raise ValueError("max_tokens must be greater than 0")
        processed_log = self.prepare_log(log)
        blocks = self._build_blocks(processed_log)
        if blocks:
            blocks = self._deduplicate_blocks(processed_log, blocks)
            blocks = self._rank_blocks(processed_log, blocks, tokenizer)
            blocks = self._select_blocks(processed_log, blocks, tokenizer, max_tokens)
        if not blocks:
            return self.fallback_compression(log, tokenizer, max_tokens, processed_log=processed_log)

        return CompressedLog(raw_log=log, selected_blocks=blocks, processed_log=processed_log)


if __name__ == "__main__":
    import json
    from itertools import islice
    from pathlib import Path

    from ...paths import DATASETS_DIR

    # model_path = Path(MODELS_DIR / "Qwen/Qwen3-1.7B")
    from ...tokenizer import HuggingFaceTokenizer

    tokenizer = HuggingFaceTokenizer("Qwen/Qwen3-1.7B")
    compressor = PositiveRuleCompressor()

    manifest_path = Path(DATASETS_DIR / "failed_gh_ci/splits/train_manifest.jsonl")

    with manifest_path.open(encoding="utf-8") as manifest:
        for row in islice(manifest, 10):
            data = json.loads(row)
            path = DATASETS_DIR / data["rawPath"]
            print(f"\n\n{path=}")
            with path.open(encoding="utf-8", newline="") as source:
                log = source.read()
            result = compressor.compress_log(log, tokenizer, 4096)
            for b in result.selected_blocks:
                print(b.n_tokens)
                print(result.processed_log.render(b.start, b.end))
            # print(result.render())
            # print(result.metrics.model_dump_json(indent=4))
