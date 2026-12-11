from typing import override

from ...models import CompressedLog, CompressionBlock, LogLine, ProcessedLog, RawLog
from ...normalization import normalize_line
from ...protocols import Compressor, Tokenizer


class BaseCompressor(Compressor):
    # -- INDEXING --
    def index_log(self, log: RawLog) -> ProcessedLog:
        log = log.splitlines()
        return ProcessedLog(lines=[LogLine(line_number=i, content=text) for i, text in enumerate(log, start=1)])

    def normalize(self, log: ProcessedLog) -> ProcessedLog:
        return ProcessedLog(
            lines=[LogLine(line_number=line.line_number, content=normalize_line(line.content)) for line in log.lines]
        )

    def prepare_log(self, log: RawLog) -> ProcessedLog:
        """Index and normalize in one pass, creating each line object once."""
        return ProcessedLog(
            lines=[
                LogLine(line_number=i, content=normalize_line(text)) for i, text in enumerate(log.splitlines(), start=1)
            ]
        )

    def fallback_compression(
        self,
        log: RawLog,
        tokenizer: Tokenizer,
        max_tokens: int,
        head_ratio=0.20,
        *,
        processed_log: ProcessedLog | None = None,
    ) -> CompressedLog:
        """Select head/tail with logarithmically many exact budget checks.

        Token counts need not be monotonic: only measured-fitting candidates
        are accepted. Search is best-effort, not a guarantee of maximal filling.
        """
        if max_tokens <= 0:
            raise ValueError("max_tokens must be greater than 0")
        if not 0 <= head_ratio <= 1:
            raise ValueError("head_ratio must be between 0 and 1")
        if processed_log is None:
            processed_log = self.prepare_log(log)
        numbered = [f"{line.line_number} {line.content}" for line in processed_log.lines]
        n = len(numbered)
        if tokenizer.count_tokens("\n".join(numbered)) <= max_tokens:
            blocks = [CompressionBlock(start=0, end=n - 1, matched_rules=[])] if n else []
            return CompressedLog(raw_log=log, processed_log=processed_log, selected_blocks=blocks)

        def fitting_count(limit, render, budget):
            # Keep the largest candidate actually observed to fit.
            low, high = 0, limit
            while low < high:
                count = (low + high + 1) // 2
                if tokenizer.count_tokens(render(count)) <= budget:
                    low = count
                else:
                    high = count - 1
            return low

        head_end = fitting_count(n, lambda count: "\n".join(numbered[:count]), int(max_tokens * head_ratio))
        head = numbered[:head_end]
        tail_count = fitting_count(n - head_end, lambda count: "\n".join(head + numbered[n - count :]), max_tokens)
        blocks = []
        if head_end:
            blocks.append(CompressionBlock(start=0, end=head_end - 1, matched_rules=[]))
        if tail_count:
            blocks.append(CompressionBlock(start=n - tail_count, end=n - 1, matched_rules=[]))
        return CompressedLog(raw_log=log, processed_log=processed_log, selected_blocks=blocks)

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
