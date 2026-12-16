"""Conservative, diagnoser-independent authorization of CI actions.

The current DecisionPolicy contract provides a Diagnosis, not the underlying
log. Text checks use the reported root cause as a heuristic, not as verified
log evidence. Enable local fixes only for tools implemented by the consumer.
"""

import re
from collections.abc import Sequence
from typing import override

from ..contracts import Action, Cause, PreviousAttempt
from ..models import Diagnosis
from ..protocols import DecisionPolicy


# Positive allowlists: identify mechanisms, not diagnoser-specific rule IDs.
# Generic timeouts, HTTP 429, authentication errors and runner shutdowns are
# deliberately not sufficient evidence for retry.
_TRANSIENT_INFRA = re.compile(
    r"\b(?:EAI_AGAIN|ECONNRESET|ETIMEDOUT|ENETUNREACH)\b"
    r"|\b(?:temporary failure in name resolution|connection (?:reset|timed out)|tcp connect error)\b"
    r"|\bserver closed connection\b"
    r"|\bunexpected disconnect while reading sideband packet\b"
    r"|\b(?:runner (?:has )?lost communication|runner was disconnected|runner is not responding)\b"
    r"|\b(?:failed to provision (?:a |the )?runner|runner provisioning fail(?:ed|ure)|no hosted runner available|all eligible runners are busy)\b"
    r"|\b(?:ERR_PNPM_FETCH_50[234])\b"
    r"|\b(?:github api|github actions service|docker hub|npm registry|pypi)\b[^\n]*\b(?:HTTP\s*50[234]|bad gateway|service unavailable|gateway timeout)\b"
    r"|\breturned error:\s*50[234]\b"
    r"|\btoolchain download failed due to a connection error\b"
    r"|\bfetch web fonts timeout\b",
    re.IGNORECASE,
)

# Persistent, policy-related, ambiguous or human-controlled conditions take
# precedence over the transient allowlist when both appear in the diagnosis.
_RETRY_VETO = re.compile(
    r"\b(?:merge conflict|automatic merge failed|bad credentials|invalid credentials|authentication failed|permission denied|access denied|unauthorized|forbidden|rate limit|too many requests|quota|spending limit|payments? (?:have )?failed|billing|shutdown signal|cancel(?:led|ed|lation)|ENOTFOUND|no such device|required GPU device|no interface for|not supported|unsupported|permanent failure)\b"
    r"|\b(?:HTTP(?: error)?\s*)?(?:401|403|429)\b(?=\s*(?:[:;,.)]|$))"
    r"|/dev/(?:nvidiactl|kfd)\b"
    r"|\bCONFLICT\s*\(",
    re.IGNORECASE,
)

_FLAKY_RECOVERY = re.compile(
    r"\b(?:passed|succeeded|successful)\s+(?:after|on|upon)\s+(?:an?\s+|the\s+)?(?:explicit\s+)?(?:rerun|retry|re-run|retrial|re-run attempt|repeated attempt)\b"
    r"|\b(?:same|unchanged)\s+(?:code|commit|sha)\b[^\n]*\b(?:passed|succeeded)\b",
    re.IGNORECASE,
)
_FLAKY_VETO = re.compile(
    r"\b(?:still fail(?:s|ed|ing)?|continues? to fail|persistent failure|never passed|did not pass|not passed|failed all (?:retries|attempts)|all retries failed)\b",
    re.IGNORECASE,
)

# Identify a formatter and a formatting failure together. Arbitrary lint rule
# violations, even if a linter advertises --fix, do not establish safe repair.
_FORMATTERS = {
    "prettier": re.compile(r"\bprettier\b[^\n]*(?:formatting (?:violations?|differences?|issues?)|code style issues|listed a file with formatting differences|(?:--check|--list-different)[^\n]*fail(?:ed|ure))|\bcode style issues found in\b", re.I),
    "rustfmt": re.compile(r"\brustfmt\b[^\n]*(?:formatting (?:difference|issue|violation|check failed)|diff in)|\bdiff in .+\.rs:\d+:\s*$", re.I),
    "ruff-format": re.compile(r"\bruff(?:\s+format|-format)\b[^\n]*(?:would reformat|would be reformatted|formatting (?:difference|issue|check failed))", re.I),
    "oxfmt": re.compile(r"\boxfmt\b[^\n]*(?:formatting (?:difference|issue|check failed)|format issues found)|\bformat issues found in above [1-9]\d* files?\b", re.I),
    "biome-format": re.compile(r"\bbiome\b[^\n]*(?:formatting (?:difference|issue|check failed)|formatter would have printed)", re.I),
}
_LOCAL_FIX_VETO = re.compile(
    r"\b(?:cannot (?:parse|format)|failed to parse|syntax error|configuration error|invalid configuration|no configuration found|not fixable|not automatically fixable|unsafe fix(?:es)?|manual(?:ly)? (?:fix|intervention)|requires? manual|permission denied|read-only file system|formatter crashed)\b",
    re.I,
)


class RuleBasedDecisionPolicy(DecisionPolicy):
    """Authorize narrowly defined actions; otherwise escalate.

    Confidence thresholds are heuristics, not calibrated risk guarantees.
    An explicit proposed_action selects the candidate when enabled. Otherwise
    infer a candidate from the diagnosed cause. Both paths use the same
    authorization checks; a rejected candidate always falls back to escalate.
    """

    def __init__(
        self,
        min_confidence: float = 0.80,
        retry_confidence: float = 0.95,
        infra_retry_confidence: float = 0.85,
        local_fix_capabilities: Sequence[str] = (),
        use_proposed_action: bool = True,
    ) -> None:
        if not 0 <= min_confidence <= retry_confidence <= 1:
            raise ValueError("Invalid confidence thresholds")
        if not 0 <= infra_retry_confidence <= 1:
            raise ValueError("Invalid infrastructure retry confidence threshold")
        if isinstance(local_fix_capabilities, str):
            raise ValueError("local_fix_capabilities must be a sequence of tool names")
        capabilities = frozenset(local_fix_capabilities)
        if capabilities - _FORMATTERS.keys():
            raise ValueError("Unknown local-fix capability")

        self.min_confidence = min_confidence
        self.retry_confidence = retry_confidence
        self.infra_retry_confidence = infra_retry_confidence
        self.local_fix_capabilities = capabilities
        self.max_retries = 1
        self.use_proposed_action = use_proposed_action

    @override
    def decide(
        self,
        diagnosis: Diagnosis,
        head_sha: str,
        previous_attempts: Sequence[PreviousAttempt],
    ) -> Action:
        candidate = diagnosis.proposed_action if self.use_proposed_action else None
        if candidate is None:
            candidate = self._infer_action(diagnosis)

        if self._authorize_action(candidate, diagnosis, head_sha, previous_attempts):
            return candidate
        return Action.ESCALATE

    @staticmethod
    def _infer_action(diagnosis: Diagnosis) -> Action:
        """Select a candidate by cause only; this does not authorize it."""
        if diagnosis.cause in (Cause.FLAKY, Cause.INFRA):
            return Action.RETRY
        if diagnosis.cause == Cause.LINT:
            return Action.LOCAL_FIX
        return Action.ESCALATE

    def _authorize_action(
        self,
        action: Action,
        diagnosis: Diagnosis,
        head_sha: str,
        previous_attempts: Sequence[PreviousAttempt],
    ) -> bool:
        """Apply identical safeguards to inferred and proposed actions."""
        # An explicit escalation is respected, even if a local action would
        # otherwise be eligible. Human-only conditions are not verified yet.
        if action == Action.ESCALATE:
            return True
        if action not in (Action.RETRY, Action.LOCAL_FIX):
            return False

        # Cause-based eligibility is necessary, never sufficient.
        if action == Action.RETRY and diagnosis.cause not in (Cause.FLAKY, Cause.INFRA):
            return False
        if action == Action.LOCAL_FIX and diagnosis.cause != Cause.LINT:
            return False

        # Also rejects NaN; do not authorize actions based on missing context.
        if not head_sha.strip() or not self.min_confidence <= diagnosis.confidence <= 1:
            return False
        if not diagnosis.evidence_lines or not diagnosis.root_cause:
            return False
        root_cause = diagnosis.root_cause.strip()
        if not root_cause:
            return False

        same_sha = tuple(a for a in previous_attempts if a.head_sha == head_sha)
        # A previous failed local intervention at the same commit is a reason
        # to escalate, not to switch between local actions indefinitely.
        retries = sum(a.action == Action.RETRY for a in same_sha)
        if retries >= self.max_retries or any(a.action == Action.LOCAL_FIX for a in same_sha):
            return False

        if action == Action.RETRY:
            if _RETRY_VETO.search(root_cause):
                return False
            if diagnosis.cause == Cause.FLAKY:
                return (
                    diagnosis.confidence >= self.retry_confidence
                    and _FLAKY_RECOVERY.search(root_cause) is not None
                    and _FLAKY_VETO.search(root_cause) is None
                )
            return (
                diagnosis.confidence >= self.infra_retry_confidence
                and _TRANSIENT_INFRA.search(root_cause) is not None
            )

        if action == Action.LOCAL_FIX:
            if _LOCAL_FIX_VETO.search(root_cause):
                return False
            # LOCAL_FIX does not specify the command in the public contract.
            # The consumer must independently identify and run the supported
            # formatter in its configured scope; never execute log text.
            tools = {name for name, pattern in _FORMATTERS.items() if pattern.search(root_cause)}
            return len(tools) == 1 and tools <= self.local_fix_capabilities

        return False
