"""Conservative deterministic diagnostic baseline for selected log lines."""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import override

from ..contracts import Cause
from ..models import CompressedLog, Diagnosis, LogLine
from ..protocols import Classifier

"""Independent diagnostic rules. Scores are heuristic, not probabilities."""


@dataclass(frozen=True, slots=True)
class DiagnosisRule:
    id: str
    cause: Cause
    strength: float
    pattern: re.Pattern[str]
    description: str
    direct: bool = True


def rule(
    rule_id: str, cause: Cause, strength: float, pattern: str, description: str, *, direct: bool = True
) -> DiagnosisRule:
    return DiagnosisRule(rule_id, cause, strength, re.compile(pattern, re.IGNORECASE), description, direct)


# Direct rules identify a concrete diagnostic; summaries identify a failed phase only.
# Intentionally separate from the compression retrieval catalogue.
# fmt: off
DIAGNOSIS_RULES: tuple[DiagnosisRule, ...] = (
    # LINT
    rule("lint.ruff", Cause.LINT, 0.90, r"^\s*(?:[^\n]+\.pyi?:\d+(?::\d+)?:?\s+)?(?:F401|F821|E501|E722|I001|UP\d{3}|B\d{3}|RUF\d{3})\s+\S", "Python lint violation"),
    rule("lint.eslint", Cause.LINT, 0.90, r"^\s*\d+:\d+\s+error\s+.+\s+(?:@?[\w.-]+/)?[\w-]+(?:-[\w-]+)+\s*$", "ESLint rule violation"),
    rule("lint.clippy", Cause.LINT, 0.90, r"^\s*error(?:\[[^]]+\])?:.*\bclippy::[\w_]+\b", "Clippy lint violation"),
    rule("lint.prettier", Cause.LINT, 0.90, r"^\s*(?:\[warn\]\s*)?Code style issues found\b", "Prettier reported formatting violations"),
    rule("lint.format", Cause.LINT, 0.80, r"^\s*(?:would reformat\s+\S|would format:\s*\S|[1-9]\d* files? would be reformatted\b)", "Formatter reported unformatted files"),
    # TYPE: static checking, not runtime TypeError.
    rule("type.tsc", Cause.TYPE, 0.92, r"(?:^|[\s:)])error\s+TS\d{4,5}\s*:\s*\S", "TypeScript compiler reported a diagnostic"),
    rule("type.mypy", Cause.TYPE, 0.92, r"^\s*[^\n]+\.pyi?:\d+(?::\d+)?:\s*error:\s*.+\s+\[[a-z][a-z0-9-]*\]\s*$", "Python static type checker reported a diagnostic"),
    rule("type.pyright", Cause.TYPE, 0.92, r"^\s*[^\n]+\.pyi?:\d+:\d+\s*-\s*error:\s*.+\(report[A-Z]\w+\)\s*$", "Pyright reported a static type diagnostic"),
    # TEST: framework-specific evidence; phase summaries alone do not prove a root cause.
    rule("test.pytest_assert", Cause.TEST, 0.90, r"^\s*E\s+(?:assert\b|AssertionError\s*:)", "pytest reported a failed assertion"),
    rule("test.pytest_failed", Cause.TEST, 0.65, r"^\s*FAILED\s+\S+\.py::\S", "pytest reported a failed test", direct=False),
    rule("test.rust_failed", Cause.TEST, 0.65, r"^\s*test\s+\S.*\s+\.\.\.\s+FAILED\s*$", "Rust test harness reported a failed test", direct=False),
    rule("test.gtest_failed", Cause.TEST, 0.65, r"^\s*\[\s*FAILED\s*\]\s+\w+\.\w+", "GoogleTest reported a failed test", direct=False),
    rule("test.unittest_failed", Cause.TEST, 0.65, r"^\s*FAIL:\s+test\S*\s*\(", "unittest reported a failed test", direct=False),
    rule("test.jest_failed", Cause.TEST, 0.65, r"^\s*FAIL\s+\S+\.(?:test|spec)\.[jt]sx?(?:\s|$)", "JavaScript test runner reported a failed test file", direct=False),
    # BUILD
    rule("build.rustc", Cause.BUILD, 0.92, r"^\s*error\[E\d{4}\]\s*:\s*\S", "Rust compiler reported an error"),
    rule("build.cpp", Cause.BUILD, 0.90, r"^\s*[^\n]+\.(?:c|cc|cpp|cxx|h|hh|hpp|cu):\d+(?::\d+)?:\s*(?:fatal\s+)?error:\s*\S", "C/C++ compiler reported an error"),
    rule("build.linker", Cause.BUILD, 0.92, r"\b(?:undefined reference to|undefined symbols? for architecture|unresolved external symbol|multiple definition of)\s+\S", "Linker reported a symbol resolution failure"),
    rule("build.cmake", Cause.BUILD, 0.80, r"^\s*CMake Error(?:\s+(?:at|in)\s+[^\n]+)?\s*:", "CMake reported a configuration failure", direct=False),
    rule("build.npm_resolve", Cause.BUILD, 0.90, r"^\s*npm\s+(?:ERR!|error)\s+(?:code\s+)?(?:ERESOLVE|ETARGET)\b", "npm could not resolve dependencies"),
    rule("build.pnpm_lock", Cause.BUILD, 0.92, r"^\s*ERR_PNPM_OUTDATED_LOCKFILE\b", "pnpm rejected an outdated lockfile"),
    rule("build.pip_resolve", Cause.BUILD, 0.90, r"^\s*ERROR:\s*(?:ResolutionImpossible\b|No matching distribution found\b|Could not find a version that satisfies the requirement\b)", "pip could not resolve a dependency"),
    rule("build.cargo_resolve", Cause.BUILD, 0.90, r"^\s*error:\s*(?:failed to select a version for|no matching package named)\b", "Cargo could not resolve a dependency"),
    # INFRA: require explicit runner-level evidence; generic network and OOM are ambiguous.
    rule("infra.runner_lost", Cause.INFRA, 0.92, r"^\s*(?:the\s+)?(?:hosted\s+|self-hosted\s+)?runner\s+(?:has lost communication|lost communication|was disconnected|has received a shutdown signal|is not responding)\b", "CI runner communication or availability failure"),
    rule("infra.runner_provision", Cause.INFRA, 0.92, r"^\s*(?:failed to provision (?:a |the )?runner|runner provisioning failed)\b", "CI runner provisioning failure"),
    # FLAKY: no single-line rule is sufficient for the initial baseline.
)
# fmt: on


@dataclass(frozen=True, slots=True)
class DiagnosticMatch:
    rule: DiagnosisRule
    line_number: int
    text: str


# Matching-only normalization. Original evidence numbers are never changed.
_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_TIMESTAMP = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z(?: |$)")
_ANNOTATION = re.compile(r"^\s*(?:##\[error\]|::error(?:\s+[^:\n]+)?::)\s*")
_NON_DIAGNOSTIC = re.compile(r"^\s*(?:\$\s|\+\s|echo\s|printf\s|##\[group\]|::group::|Run\s)", re.I)


def _normalize(content: str) -> str:
    content = _ANSI.sub("", content).removeprefix("\ufeff")
    content = _TIMESTAMP.sub("", content, count=1)
    return _ANNOTATION.sub("", content, count=1)


class RuleBasedDiagnoser(Classifier):
    """Classify by strongest evidence per cause, abstaining on conflicts."""

    def __init__(self, min_strength: float = 0.60, min_margin: float = 0.15) -> None:
        if not 0 <= min_strength <= 1 or not 0 <= min_margin <= 1:
            raise ValueError("Thresholds must be between 0 and 1")
        self.min_strength = min_strength
        self.min_margin = min_margin

    @override
    def classify(self, log: CompressedLog) -> Diagnosis:
        # Integration adapter: use the selected structured lines, never the raw log.
        return self.diagnose(log.text)

    def diagnose(self, lines: Sequence[LogLine]) -> Diagnosis:
        matches = self._match(lines)
        if not matches:
            return self._unknown(())

        grouped: dict[Cause, list[DiagnosticMatch]] = {}
        for match in matches:
            grouped.setdefault(match.rule.cause, []).append(match)

        # Max, not sum: repeated lines or overlapping regexes cannot inflate scores.
        ranked = sorted(grouped.values(), key=lambda group: -max(m.rule.strength for m in group))
        winner = ranked[0]
        strongest = max(winner, key=lambda m: (m.rule.strength, m.rule.direct, -m.line_number))
        score = strongest.rule.strength
        if score < self.min_strength:
            return self._unknown(winner)

        runner_up = max(m.rule.strength for m in ranked[1]) if len(ranked) > 1 else 0.0
        if len(ranked) > 1 and (score == runner_up or score - runner_up < self.min_margin):
            return self._unknown([m for group in ranked for m in group])

        # A runner outage does not erase evidence of a real code failure.
        if strongest.rule.cause == Cause.INFRA and any(
            m.rule.cause in {Cause.TEST, Cause.TYPE, Cause.BUILD, Cause.LINT} for m in matches
        ):
            return self._unknown(matches)

        # Summary rules may identify the failed phase without explaining its root cause.
        direct_matches = [m for m in winner if m.rule.direct]
        root_cause = None
        if direct_matches:
            anchor = max(direct_matches, key=lambda m: (m.rule.strength, -m.line_number))
            root_cause = f"{anchor.rule.description}: {anchor.text.strip()}"[:500]

        return Diagnosis(
            cause=strongest.rule.cause,
            confidence=score,
            evidence_lines=self._evidence(winner),
            root_cause=root_cause,
            proposed_action=None,
        )

    @staticmethod
    def _match(lines: Sequence[LogLine]) -> list[DiagnosticMatch]:
        matches = []
        for line in lines:
            text = _normalize(line.content)
            if _NON_DIAGNOSTIC.match(text):
                continue
            for rule in DIAGNOSIS_RULES:
                if rule.pattern.search(text):
                    matches.append(DiagnosticMatch(rule, line.line_number, text))
        return matches

    @staticmethod
    def _evidence(matches: Sequence[DiagnosticMatch]) -> list[int]:
        ranked = sorted(matches, key=lambda m: (-m.rule.strength, not m.rule.direct, m.line_number))
        selected: set[int] = set()
        for match in ranked:
            selected.add(match.line_number)
            if len(selected) == 20:
                break
        return sorted(selected)

    @classmethod
    def _unknown(cls, matches: Sequence[DiagnosticMatch]) -> Diagnosis:
        return Diagnosis(
            cause=Cause.UNKNOWN,
            confidence=0.0,
            evidence_lines=cls._evidence(matches),
            root_cause=None,
        )
