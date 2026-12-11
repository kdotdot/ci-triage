"""Controls for experiments and smoke tests."""

from ci_triage.contracts import Action
from ci_triage.protocols import Tokenizer


class CharacterTokenizer(Tokenizer):
    """UTF-8 byte control for smoke tests, NOT an LLM token estimator."""

    def encode(self, text, *, add_special_tokens=False):
        return list(text.encode("utf-8"))


class EscalatePolicy:
    def decide(self, diagnosis, *, head_sha, previous_attempts):
        return Action.ESCALATE
