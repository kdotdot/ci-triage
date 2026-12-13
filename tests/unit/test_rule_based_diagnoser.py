import pytest

from ci_triage.contracts import Cause
from ci_triage.diagnosis.rule_based_diagnoser import RuleBasedDiagnoser
from ci_triage.models import LogLine


def diagnose(*texts: str):
    lines = [LogLine(line_number=i * 10 + 1, content=text) for i, text in enumerate(texts)]
    return RuleBasedDiagnoser().diagnose(lines)


@pytest.mark.parametrize(
    ("text", "cause"),
    [
        ("src/main.ts(12,5): error TS2322: Type string is not assignable", Cause.TYPE),
        ("main.py:42: error: Incompatible types [assignment]", Cause.TYPE),
        ("src/main.py:1:1: F401 unused import", Cause.LINT),
        ("[warn] Code style issues found in 1 file.", Cause.LINT),
        ("E   AssertionError: expected 1 got 2", Cause.TEST),
        ("FAILED tests/test_math.py::test_add - AssertionError", Cause.TEST),
        ("error[E0308]: mismatched types", Cause.BUILD),
        ("npm ERR! code ERESOLVE", Cause.BUILD),
        ("##[error]The runner has lost communication with the server", Cause.INFRA),
        ("2026-12-01T10:00:00.123Z \x1b[31merror TS2322: bad type\x1b[0m", Cause.TYPE),
        ("Process completed with exit code 1.", Cause.UNKNOWN),
        ("CUDA out of memory", Cause.UNKNOWN),
        ("retrying failed test", Cause.UNKNOWN),
        ("TypeError: unsupported operand", Cause.UNKNOWN),
        ('echo "error TS2322: example"', Cause.UNKNOWN),
        ("Connection timed out", Cause.UNKNOWN),
    ],
)
def test_causes(text, cause):
    assert diagnose(text).cause == cause


def test_empty():
    result = diagnose()
    assert result.cause == Cause.UNKNOWN
    assert result.evidence_lines == []
    assert result.root_cause is None


def test_conflicting_causes():
    result = diagnose("error TS2322: bad type", "error[E0308]: mismatched types")
    assert result.cause == Cause.UNKNOWN
    assert result.evidence_lines == [1, 11]


def test_runner_failure_explains_failed_phase_summary():
    result = diagnose("FAILED tests/test_math.py::test_add", "The runner lost communication")
    assert result.cause == Cause.INFRA
    assert result.evidence_lines == [11]


def test_runner_does_not_hide_direct_test_failure():
    result = diagnose("E   AssertionError: expected 1 got 2", "The runner lost communication")
    assert result.cause == Cause.UNKNOWN
    assert result.evidence_lines == [1, 11]


def test_summary_does_not_invent_root():
    result = diagnose("FAILED tests/test_math.py::test_add")
    assert result.cause == Cause.TEST
    assert result.root_cause is None


def test_repetition_does_not_increase_confidence():
    text = "error TS2322: bad type"
    assert diagnose(text).confidence == diagnose(*([text] * 100)).confidence


def test_evidence_cap_and_original_indices():
    result = diagnose(*(["error TS2322: bad type"] * 25))
    assert result.evidence_lines == list(range(1, 201, 10))


def test_specific_diagnostic_beats_phase_summary():
    result = diagnose("npm ERR! code ERESOLVE", "FAILED tests/test_math.py::test_add")
    assert result.cause == Cause.BUILD
    assert result.evidence_lines == [1]
