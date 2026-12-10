import re

from ..models import CompressionRule
from .patterns import DIAGNOSTIC_PATTERNS, TERMINAL_WRAPPER


def match_diagnostics(line: str) -> tuple[CompressionRule, ...]:
    """Return all matching retrieval rules, in catalog order."""
    if TERMINAL_WRAPPER.fullmatch(line):
        return (next(r for r in DIAGNOSTIC_PATTERNS if r.id == "general.exit"),)
    matches = tuple(r for r in DIAGNOSTIC_PATTERNS if r.pattern.search(line))
    # The pnpm generic code also matches lifecycle wrappers: suppress only that overlap.
    if any(r.id == "node.lifecycle" for r in matches) and re.search(r"\bERR_PNPM_RECURSIVE_RUN_FIRST_FAIL\b", line):
        matches = tuple(r for r in matches if r.id != "node.pnpm")
    fallback_ids = {"general.error", "general.failed", "general.fatal", "general.warning"}
    if any(r.family != "general" for r in matches):
        matches = tuple(r for r in matches if r.id not in fallback_ids)
    return matches


def line_relevance(line: str) -> float:
    return max((r.weight for r in match_diagnostics(line)), default=0.0)


# def relevance(block: str) -> float:
#     """R(b): maximum line relevance, not sum; physical LF lines."""
#     return max((line_relevance(line) for line in block.split("\n")), default=0.0)
