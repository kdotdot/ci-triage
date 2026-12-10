from typing import override

from ...models import CompressedLog, CompressionBlock, LogLine, ProcessedLog, RawLog
from ...protocols import Compressor, Tokenizer
from ..patterns import ANSI_PATTERN, TIMESTAMP_PATTERN


class BaseCompressor(Compressor):
    # -- INDEXING --
    def index_log(self, log: RawLog) -> ProcessedLog:
        log = log.splitlines()
        return ProcessedLog(lines=[LogLine(line_number=i, content=text) for i, text in enumerate(log, start=1)])

    # -- NORMALIZATION --
    def _remove_timestamps(self, text: str) -> str:
        return TIMESTAMP_PATTERN.sub("", text, count=1)

    def _remove_ansi(self, text: str) -> str:
        return ANSI_PATTERN.sub("", text)

    def _standardize_eol(self, text: str) -> str:
        return text.removesuffix("\r")

    def _remove_BOM(self, text: str) -> str:
        return text.removeprefix("\ufeff")

    def normalize(self, log: ProcessedLog) -> ProcessedLog:
        """Normalize a separate view for matching; never change original line numbers."""
        normalized = []
        for line in log.lines:
            text = self._standardize_eol(line.content)
            if line.line_number == 1:
                text = self._remove_BOM(text)
            text = self._remove_timestamps(self._remove_ansi(text))
            normalized.append(LogLine(line_number=line.line_number, content=text))
        return ProcessedLog(lines=normalized)

    def fallback_compression(
        self, log: RawLog, tokenizer: Tokenizer, max_tokens: int, head_ratio=0.20
    ) -> CompressedLog:
        """Return inclusive head/tail blocks, without exceeding the numbered-text budget."""
        processed_log = self.index_log(log)
        processed_log = self.normalize(processed_log)
        if max_tokens <= 0:
            raise ValueError("max_tokens must be greater than 0")
        if not 0 <= head_ratio <= 1:
            raise ValueError("head_ratio must be between 0 and 1")
        if not log:
            return []

        head_budget = int(max_tokens * head_ratio)
        head_end = 0  # Exclusive boundary while selecting the head.
        if head_budget:
            for end in range(1, len(log) + 1):
                if tokenizer.count_tokens(processed_log.render(end_idx=end)) > head_budget:
                    break
                head_end = end
        head_tokens = tokenizer.count_tokens(processed_log.render(end_idx=head_end))

        # Allocate all unused budget to the tail, without overlapping the head.
        tail_start = len(log)
        for start in range(len(log) - 1, head_end - 1, -1):
            if tokenizer.count_tokens(processed_log.render(start_idx=start)) + head_tokens > max_tokens:
                break
            tail_start = start

        rail_tokens = tokenizer.count_tokens(processed_log.render(start_idx=tail_start))

        head_block = CompressionBlock(start=0, end=head_end, n_tokens=head_tokens, matched_rules=[])
        tail_block = CompressionBlock(start=tail_start, end=len(log) + 1, n_tokens=rail_tokens, matched_rules=[])

        return CompressedLog(raw_log=log, processed_log=processed_log, selected_blocks=[head_block, tail_block])

    @override
    def compress_log(self, log: RawLog, tokenizer: Tokenizer, max_tokens: int) -> CompressedLog:
        return self.fallback_compression(log, tokenizer, max_tokens)


if __name__ == "__main__":
    import json
    from itertools import islice
    from pathlib import Path

    from ...paths import DATASETS_DIR

    # model_path = Path(MODELS_DIR / "Qwen/Qwen3-1.7B")
    from ...tokenizer import HuggingFaceTokenizer

    tokenizer = HuggingFaceTokenizer("Qwen/Qwen3-1.7B")
    compressor = BaseCompressor()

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
            # print(result)
            # print(result.metrics.model_dump_json(indent=4))
            break
