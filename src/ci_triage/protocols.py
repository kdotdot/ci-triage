from abc import abstractmethod
from collections.abc import Sequence
from typing import Protocol

from .models import CompressedLog, RawLog


class Tokenizer(Protocol):
    @abstractmethod
    def encode(self, text: str, *, add_special_tokens: bool = False) -> Sequence[int]: ...

    def count_tokens(self, text: str) -> int:
        return len(self.encode(text, add_special_tokens=False))


class Compressor(Protocol):
    @abstractmethod
    def compress_log(self, log: RawLog, tokenizer: Tokenizer, max_tokens: int) -> CompressedLog: ...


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
