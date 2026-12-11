import pytest

from ci_triage.compression.compressors.base_compressor import BaseCompressor
from ci_triage.compression.compressors.positive_rule_compressor import PositiveRuleCompressor
from ci_triage.diagnosis.rule_based_diagnoser import RuleBasedDiagnoser
from ci_triage.normalization import normalize_line
from evaluation.components import CharacterTokenizer


class CountingTokenizer(CharacterTokenizer):
    def __init__(self):
        self.calls = 0

    def count_tokens(self, text):
        self.calls += 1
        return super().count_tokens(text)


def test_fallback_tokenizes_logarithmically_and_checks_full_fit_once():
    log = "\n".join("ok" for _ in range(1000))
    tokenizer = CountingTokenizer()
    result = BaseCompressor().compress_log(log, tokenizer, 4096)
    assert tokenizer.calls <= 22
    assert len(result.text) > 500
    assert result.get_n_tokens(tokenizer) <= 4096
    tokenizer = CountingTokenizer()
    result = BaseCompressor().compress_log(log, tokenizer, 100000)
    assert tokenizer.calls == 1
    assert len(result.text) == 1000


def test_nonadditive_nonmonotonic_counts_never_overflow():
    class Tokenizer:
        def count_tokens(self, text):
            lines = len(text.splitlines())
            return len(text) + (100 if lines % 3 == 0 else 0) if text else 0

    for budget in (1, 25, 50, 100):
        result = BaseCompressor().compress_log("\n".join("ok" for _ in range(100)), Tokenizer(), budget)
        assert result.get_n_tokens(Tokenizer()) <= budget


@pytest.mark.parametrize("padding", ["x" * 1000, "progress " * 200])
def test_oversized_context_preserves_fitting_diagnostic(padding):
    log = padding + "\nerror TS2322: bad type\n" + padding
    result = PositiveRuleCompressor().compress_log(log, CharacterTokenizer(), 128)
    assert [line.line_number for line in result.text] == [2]
    assert result.get_n_tokens(CharacterTokenizer()) <= 128
    assert RuleBasedDiagnoser().classify(result).cause == "type"
    assert result.get_original_lines()[0].content == log.splitlines()[1]


def test_oversized_anchor_does_not_hide_another_fitting_anchor():
    log = "error TS2322: " + "x" * 1000 + "\nerror TS2322: short"
    result = PositiveRuleCompressor().compress_log(log, CharacterTokenizer(), 64)
    assert [line.line_number for line in result.text] == [2]
    assert result.get_n_tokens(CharacterTokenizer()) <= 64


@pytest.mark.parametrize("log", ["normal progress\nfinished", "error TS2322: " + "x" * 1000])
def test_positive_fallback_prepares_once(log):
    class Compressor(PositiveRuleCompressor):
        calls = 0

        def prepare_log(self, log):
            self.calls += 1
            return super().prepare_log(log)

    compressor = Compressor()
    compressor.compress_log(log, CharacterTokenizer(), 128)
    assert compressor.calls == 1


def test_shared_normalization_preserves_original_evidence():
    original = "\x1b[31m\ufeff2026-12-11T12:00:00Z error TS2322: bad type\x1b[0m\r\n"
    assert normalize_line(original.splitlines()[0]) == "error TS2322: bad type"
    result = PositiveRuleCompressor().compress_log(original, CharacterTokenizer(), 128)
    assert result.text[0].content == "error TS2322: bad type"
    assert result.get_original_lines()[0].content == original.splitlines()[0]
    assert RuleBasedDiagnoser().classify(result).cause == "type"
