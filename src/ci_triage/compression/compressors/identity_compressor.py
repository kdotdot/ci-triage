"""Uncompressed control. May exceed the budget; evaluation reports that explicitly."""

from ...models import CompressedLog, CompressionBlock
from .base_compressor import BaseCompressor


class IdentityCompressor(BaseCompressor):
    def compress_log(self, log, tokenizer, max_tokens=4096):
        if max_tokens <= 0:
            raise ValueError("max_tokens must be positive")
        processed = self.index_log(log)
        blocks = [CompressionBlock(start=0, end=len(processed) - 1, matched_rules=[])] if len(processed) else []
        return CompressedLog(raw_log=log, processed_log=processed, selected_blocks=blocks)
