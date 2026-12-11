from abc import abstractmethod
from collections.abc import Sequence
from typing import Protocol

from .contracts import Action, PreviousAttempt
from .models import CompressedLog, Diagnosis, RawLog


class Tokenizer(Protocol):
    @abstractmethod
    def encode(self, text: str, *, add_special_tokens: bool = False) -> Sequence[int]: ...

    def count_tokens(self, text: str) -> int:
        return len(self.encode(text, add_special_tokens=False))


class Compressor(Protocol):
    @abstractmethod
    def compress_log(self, log: RawLog, tokenizer: Tokenizer, max_tokens: int = 4096) -> CompressedLog: ...


class Classifier(Protocol):
    @abstractmethod
    def classify(self, log: CompressedLog) -> Diagnosis: ...


class DecisionPolicy(Protocol):
    @abstractmethod
    def decide(
        self,
        diagnosis: Diagnosis,
        *,
        head_sha: str,
        previous_attempts: Sequence[PreviousAttempt],
    ) -> Action: ...


def compression_settings(diagnoser, tokenizer, max_tokens):
    """Diagnosers may reserve context and supply their own vocabulary."""
    configure = getattr(diagnoser, "compression_settings", None)
    return configure(tokenizer, max_tokens) if configure else (tokenizer, max_tokens)
