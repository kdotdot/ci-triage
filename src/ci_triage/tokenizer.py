from collections.abc import Sequence
from pathlib import Path
from typing import override

from .paths import MODELS_DIR
from .protocols import Tokenizer


class HuggingFaceTokenizer(Tokenizer):
    def __init__(self, model_name: str) -> None:
        from transformers import AutoTokenizer

        model_path = Path(MODELS_DIR / model_name)
        self.tokenizer = AutoTokenizer.from_pretrained(
            model_path,
            local_files_only=True,
            use_fast=True,
        )

    @override
    def encode(self, text: str, *, add_special_tokens: bool = False) -> Sequence[int]:
        return self.tokenizer.encode(
            text,
            add_special_tokens=add_special_tokens,
        )


class LlamaCppTokenizer(Tokenizer):
    def __init__(self, model_name: str) -> None:
        from llama_cpp import Llama

        model_path = Path(MODELS_DIR / model_name)
        self.tokenizer = Llama(
            model_path=str(model_path),
            vocab_only=True,
            n_gpu_layers=0,
            verbose=False,
        )

    @override
    def encode(self, text: str, *, add_special_tokens: bool = False) -> Sequence[int]:
        return self.tokenizer.tokenize(
            text.encode("utf-8"),
            add_bos=add_special_tokens,
            special=False,
        )
