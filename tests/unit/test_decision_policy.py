"""Action eligibility is independent of model-proposed actions."""

import pytest

from ci_triage.contracts import PreviousAttempt
from ci_triage.decision.rule_based_policy import RuleBasedDecisionPolicy
from ci_triage.models import Diagnosis


@pytest.mark.parametrize(
    "cause,confidence,root,lines,expected",
    [
        ("flaky", 0.95, "Passed after rerun", [1], "retry"),
        ("flaky", 0.949, "Passed after rerun", [1], "escalate"),
        ("flaky", 1.0, None, [1], "escalate"),
        ("flaky", 1.0, "Passed after rerun", [], "escalate"),
        ("lint", 0.8, None, [1], "local-fix"),
        ("lint", 0.799, "Formatting", [1], "escalate"),
        ("lint", 1.0, "Formatting", [], "escalate"),
        ("infra", 1.0, "Network failure", [1], "escalate"),
        ("type", 1.0, "Type error", [1], "escalate"),
        ("build", 1.0, "Compiler error", [1], "escalate"),
        ("test", 1.0, "Failed assertion", [1], "escalate"),
        ("unknown", 1.0, "Unknown", [1], "escalate"),
    ],
)
@pytest.mark.parametrize("proposed_action", [None, "retry", "local-fix", "needs-human"])
def test_action_eligibility(cause, confidence, root, lines, expected, proposed_action):
    diagnosis = Diagnosis(
        cause=cause,
        confidence=confidence,
        root_cause=root,
        evidence_lines=lines,
        proposed_action=proposed_action,
    )
    assert RuleBasedDecisionPolicy().decide(diagnosis, "sha", []) == expected


def test_retry_for_same_commit_counts_across_causes():
    diagnosis = Diagnosis(cause="flaky", confidence=1.0, root_cause="Rerun passed", evidence_lines=[1])
    history = [PreviousAttempt(headSha="sha", cause="infra", action="retry")]
    assert RuleBasedDecisionPolicy().decide(diagnosis, "sha", history) == "escalate"
    assert RuleBasedDecisionPolicy().decide(diagnosis, "new-sha", history) == "retry"


@pytest.mark.parametrize("minimum,retry", [(-0.1, 0.95), (0.8, 1.1), (0.9, 0.8)])
def test_invalid_thresholds(minimum, retry):
    with pytest.raises(ValueError, match="thresholds"):
        RuleBasedDecisionPolicy(min_confidence=minimum, retry_confidence=retry)
