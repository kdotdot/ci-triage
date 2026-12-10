from collections.abc import Sequence
from typing import Protocol

from .models import CompressedLog, RawLog


class Tokenizer(Protocol):
    def encode(self, text: str, *, add_special_tokens: bool = False) -> Sequence[int]: ...


class Compressor(Protocol):
    def compress_log(
        self,
        log: RawLog,
        max_tokens: int,
    ) -> CompressedLog: ...


# class Classifier(Protocol):
#     def classify(
#         self,
#         log: CompressedLog,
#     ) -> Diagnosis: ...


# class DecisionPolicy(Protocol):
#     def should_escalate(
#         self,
#         diagnosis: Diagnosis,
#     ) -> bool: ...
