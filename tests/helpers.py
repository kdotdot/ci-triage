from ci_triage.protocols import Tokenizer


class CharacterTokenizer(Tokenizer):
    """UTF-8 byte counter for tests; not an LLM token estimator."""

    def encode(self, text, *, add_special_tokens=False):
        return list(text.encode("utf-8"))
