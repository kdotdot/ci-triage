"""Deterministic diagnosis of selected log lines.

Scores are heuristic evidence strengths, not calibrated probabilities or
permission to act. Operational eligibility belongs to DecisionPolicy.
"""

import math
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from typing import override

from ..contracts import Cause
from ..models import CompressedLog, Diagnosis, LogLine
from ..normalization import normalize_line
from ..protocols import Classifier

PRINT_CAUSE: bool = False


def _report_cause(
    cause: Cause,
    lines: Sequence[LogLine],
    *,
    reason: str | None = None,
    rule_id: str | None = None,
) -> None:
    if not PRINT_CAUSE:
        return

    header = f"[RuleBasedDiagnoser] cause={cause.value}"
    if reason is not None:
        header += f" abstention={reason}"
    if rule_id is not None:
        header += f" rule={rule_id}"

    # Preserve the complete input, including original line numbers and content.
    log_text = "\n".join(f"{line.line_number}: {line.content}" for line in lines)
    print(
        f"{header} lines={len(lines)}\n----- BEGIN LOG -----\n{log_text}\n----- END LOG -----",
        file=sys.stderr,
    )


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
    rule("lint.ruff", Cause.LINT, 0.90, r"^\s*(?:[^\n]+\.pyi?:\d+(?::\d+)?:?\s+)?(?:[EFWIBNQSTACD]\d{3,4}|(?:UP|RUF|ANN|ARG|ASYNC|BLE|COM|DTZ|EM|ERA|EXE|FA|FBT|FIX|FLY|FURB|G|ICN|INP|INT|ISC|LOG|NPY|PD|PERF|PGH|PIE|PL[CERW]|PT|PTH|PYI|RET|RSE|S|SIM|SLF|SLOT|TCH|TC|TID|TRY|YTT)\d{3,4})\s+\S", "Python lint violation"),
    rule("lint.eslint", Cause.LINT, 0.90, r"^\s*\d+:\d+\s+error\s+.+?\s+(?:(?:@?[\w.-]+/)+[\w-]+|[\w-]+(?:-[\w-]+)+|semi|quotes|indent|curly|camelcase|eqeqeq|strict|radix|yoda|complexity)\s*$", "ESLint rule violation"),
    rule("lint.clippy", Cause.LINT, 0.90, r"^\s*error(?:\[[^]]+\])?:.*\bclippy::[\w_]+\b", "Clippy lint violation"),
    rule("lint.prettier", Cause.LINT, 0.90, r"^\s*(?:\[warn\]\s*)?Code style issues found\b", "Prettier reported formatting violations"),
    rule("lint.format", Cause.LINT, 0.80, r"^\s*(?:would reformat\s+\S|would format:\s*\S|[1-9]\d* files? would be reformatted\b)", "Formatter reported unformatted files"),
    rule("lint.oxlint", Cause.LINT, 0.92, r"^\s*(?:[×✖]\s*)?(?:eslint(?:-[\w-]+)?|typescript|unicorn|oxc|react(?:-[\w-]+)?|import|jsx-a11y|jest|vitest)\([\w-]+\)\s*:", "Oxlint reported a lint violation"),
    rule("lint.biome", Cause.LINT, 0.90, r"^\s*[^\n]+:\d+:\d+\s+lint/[\w/.-]+(?:\s|$)", "Biome reported a lint violation"),
    rule("lint.biome_format", Cause.LINT, 0.85, r"^\s*(?:[×✖]\s*)?Formatter would have printed the following content\b", "Biome reported a formatting difference"),
    rule("lint.rustfmt", Cause.LINT, 0.83, r"^\s*Diff in .+\.rs:\d+:\s*$", "rustfmt reported a formatting difference"),
    rule("lint.eslint_summary", Cause.LINT, 0.70, r"^\s*[✖×]\s+\d+ problems?\s*\([1-9]\d* errors?[,)]", "ESLint reported errors", direct=False),
    rule("lint.format_summary", Cause.LINT, 0.70, r"^\s*(?:[1-9]\d* files? (?:would be|need to be) formatted|formatting check failed)\b", "Formatting check failed", direct=False),
    # Formatting and lint diagnostics observed in TRAIN (no tool command alone).
    rule("lint.oxfmt_format_issues", Cause.LINT, 0.95, r"^\s*Format issues found in above [1-9]\d* files?\b", "Formatter reported formatting differences"),
    rule("lint.eslint_warning_limit", Cause.LINT, 0.95, r"^\s*ESLint found too many warnings\s*\(maximum:\s*\d+\)", "ESLint exceeded its warning limit"),
    rule("lint.type_import", Cause.LINT, 0.90, r"^\s*(?:[^\n]+\.[cm]?[jt]sx?:\d+:\d+:\s*)?Imports?\s+.+?\s+(?:are|is) only used as types?\b", "Lint rule requires type-only imports"),
    rule("lint.useless_void", Cause.LINT, 0.90, r"^\s*(?:[^\n]+\.[cm]?[jt]sx?:\d+:\d+:\s*)?void operator is useless here\b", "Lint rule reported a useless void operator"),
    # TYPE: static checking, not runtime TypeError.
    rule("type.tsc", Cause.TYPE, 0.92, r"(?:^|[\s:)])error\s+TS\d{4,5}\s*:\s*\S", "TypeScript compiler reported a diagnostic"),
    rule("type.mypy", Cause.TYPE, 0.92, r"^\s*[^\n]+\.pyi?:\d+(?::\d+)?:\s*error:\s*.+\s+\[[a-z][a-z0-9-]*\]\s*$", "Python static type checker reported a diagnostic"),
    rule("type.pyright", Cause.TYPE, 0.92, r"^\s*[^\n]+\.pyi?:\d+:\d+\s*-\s*error:\s*.+\(report[A-Z]\w+\)\s*$", "Pyright reported a static type diagnostic"),
    rule("type.tsc_compact", Cause.TYPE, 0.91, r"^\s*TS\d{4,5}\s*:\s*\S", "TypeScript diagnostic"),
    rule("type.pyright_summary", Cause.TYPE, 0.65, r"^\s*[1-9]\d* errors?,\s*\d+ warnings?,\s*\d+ informations?\s*$", "Static checker reported errors", direct=False),
    rule("type.mypy_summary", Cause.TYPE, 0.72, r"^\s*Found [1-9]\d* errors? in \d+ files? \(checked \d+ source files?\)", "mypy reported errors", direct=False),
    # Semantic static-type messages, including annotation output without TS codes.
    rule("type.not_assignable", Cause.TYPE, 0.94, r"^\s*(?:[^\n]+\.[cm]?[jt]sx?:\d+:\d+:\s*)?(?:Type|Argument of type)\s+.+?\s+is not assignable to\s+(?:parameter of\s+)?type\s+\S", "Static type assignment mismatch"),
    rule("type.property_missing", Cause.TYPE, 0.94, r"^\s*(?:[^\n]+\.[cm]?[jt]sx?:\d+:\d+:\s*)?Property\s+.+?\s+does not exist on type\s+\S", "Property missing from static type"),
    rule("type.export_missing", Cause.TYPE, 0.92, r"^\s*(?:[^\n]+\.[cm]?[jt]sx?:\d+:\d+:\s*)?Module\s+.+?\s+has no exported member\s+\S", "Static module export diagnostic"),
    rule("type.invalid_type_form", Cause.TYPE, 0.92, r"^\s*Expected a type form, got instance of\s+\S", "Static checker rejected a type form"),
    rule("type.overload_mismatch", Cause.TYPE, 0.92, r"^\s*No matching overload found for function\s+\S", "Static checker found no matching overload"),
    rule("type.attribute_assignment", Cause.TYPE, 0.92, r"^\s*`[^`]+`\s+is not assignable to attribute\s+`[^`]+`\s+with type\s+`[^`]+`", "Static checker rejected an attribute assignment"),
    # TEST: framework-specific evidence; phase summaries alone do not prove a root cause.
    rule("test.pytest_assert", Cause.TEST, 0.90, r"^\s*E\s+(?:assert\b|AssertionError\s*:)", "pytest reported a failed assertion"),
    rule("test.pytest_failed", Cause.TEST, 0.65, r"^\s*FAILED\s+\S+\.py::\S", "pytest reported a failed test", direct=False),
    rule("test.rust_failed", Cause.TEST, 0.65, r"^\s*test\s+\S.*\s+\.\.\.\s+FAILED\s*$", "Rust test harness reported a failed test", direct=False),
    rule("test.gtest_failed", Cause.TEST, 0.65, r"^\s*\[\s*FAILED\s*\]\s+\w+\.\w+", "GoogleTest reported a failed test", direct=False),
    rule("test.unittest_failed", Cause.TEST, 0.65, r"^\s*FAIL:\s+test\S*\s*\(", "unittest reported a failed test", direct=False),
    rule("test.jest_failed", Cause.TEST, 0.65, r"^\s*FAIL\s+\S+\.(?:test|spec)\.[jt]sx?(?:\s|$)", "JavaScript test runner reported a failed test file", direct=False),
    rule("test.js_assert", Cause.TEST, 0.87, r"^\s*AssertionError\s*:\s*(?:expected\b|actual\b)", "Assertion failure", direct=False),
    rule("test.js_summary", Cause.TEST, 0.65, r"^\s*(?:Test Files|Test Suites|Tests)\s*:?\s*[1-9]\d* failed\b", "Test runner reported failures", direct=False),
    rule("test.vitest_failed", Cause.TEST, 0.66, r"^\s*(?:FAIL\s+\S+\s+>|❯\s+\S+\.(?:test|spec)\.[jt]sx?\s*\([^)]*[1-9]\d* failed)", "Vitest reported failed tests", direct=False),
    rule("test.playwright_failed", Cause.TEST, 0.65, r"^\s*[1-9]\d* failed\s*$", "Test runner reported failed tests", direct=False),
    rule("test.pytest_summary", Cause.TEST, 0.65, r"^\s*=+\s*[1-9]\d* failed(?:,|\s|=)", "pytest reported failed tests", direct=False),
    # Concrete assertions rather than generic failed-test headers or timeouts.
    rule("test.playwright_assertion", Cause.TEST, 0.90, r"^\s*Error:\s*expect\([^\n]*?\)\.(?:not\.)?to\w+\([^\n]*?\)\s*(?:failed\b|//\s*(?:Object\.is equality|indexOf|deep equality))", "Test runner reported an assertion mismatch"),
    rule("test.snapshot_mismatch", Cause.TEST, 0.90, r"^\s*(?:Error:\s*)?Snapshot\s+`[^`]+`\s+mismatched\b", "Test snapshot mismatch"),
    rule("test.rust_assertion", Cause.TEST, 0.90, r"^\s*assertion\s+`[^`]+`\s+failed\b", "Rust assertion failed"),
    rule("test.pytest_assert_compact", Cause.TEST, 0.90, r"^\s*FAILED\s+\S+\.py::\S+\s+-\s+AssertionError\b", "pytest reported an assertion failure"),
    # BUILD
    rule("build.rustc", Cause.BUILD, 0.92, r"^\s*error\[E\d{4}\]\s*:\s*\S", "Rust compiler reported an error"),
    rule("build.cpp", Cause.BUILD, 0.90, r"^\s*[^\n]+\.(?:c|cc|cpp|cxx|h|hh|hpp|cu):\d+(?::\d+)?:\s*(?:fatal\s+)?error:\s*\S", "C/C++ compiler reported an error"),
    rule("build.linker", Cause.BUILD, 0.92, r"\b(?:undefined reference to|undefined symbols? for architecture|unresolved external symbol|multiple definition of)\s+\S", "Linker reported a symbol resolution failure"),
    rule("build.cmake", Cause.BUILD, 0.80, r"^\s*CMake Error(?:\s+(?:at|in)\s+[^\n]+)?\s*:", "CMake reported a configuration failure", direct=False),
    rule("build.npm_resolve", Cause.BUILD, 0.90, r"^\s*npm\s+(?:ERR!|error)\s+(?:code\s+)?(?:ERESOLVE|ETARGET)\b", "npm could not resolve dependencies"),
    rule("build.pnpm_lock", Cause.BUILD, 0.92, r"^\s*(?:Error:\s*)?\[?ERR_PNPM_OUTDATED_LOCKFILE\b", "pnpm rejected an outdated lockfile"),
    rule("build.pip_resolve", Cause.BUILD, 0.90, r"^\s*ERROR:\s*(?:ResolutionImpossible\b|No matching distribution found\b|Could not find a version that satisfies the requirement\b)", "pip could not resolve a dependency"),
    rule("build.cargo_resolve", Cause.BUILD, 0.90, r"^\s*error:\s*(?:failed to select a version for|no matching package named)\b", "Cargo could not resolve a dependency"),
    rule("build.pnpm_resolve", Cause.BUILD, 0.91, r"^\s*(?:Error:\s*)?\[?ERR_PNPM_(?:NO_MATCHING_VERSION|LOCKFILE_CONFIG_MISMATCH|PEER_DEP_ISSUES|FROZEN_LOCKFILE_WITH_OUTDATED_LOCKFILE)\b", "pnpm dependency or lockfile failure"),
    rule("build.yarn_resolve", Cause.BUILD, 0.91, r"^\s*(?:➤\s*)?YN(?:0028|0082)\s*:", "Yarn dependency or lockfile failure"),
    rule("build.bundler", Cause.BUILD, 0.88, r"^\s*(?:\[vite(?:\s*:[^\]]+)?\]\s*)?(?:\[?rollup\]?\s*[:：]\s*)?(?:RollupError\s*:\s*|Could not resolve\s+.+\s+from\s+|Module not found:\s*Error:\s*Can't resolve\s+)", "Bundler module resolution or build error"),
    rule("build.webpack", Cause.BUILD, 0.65, r"^\s*ERROR in\s+\S", "Webpack reported a build failure", direct=False),
    rule("build.esbuild", Cause.BUILD, 0.88, r"^\s*(?:✘\s*)?\[ERROR\]\s+(?:Could not resolve|No matching export|Unexpected)\b", "esbuild reported a build diagnostic"),
    rule("build.wheel", Cause.BUILD, 0.85, r"^\s*(?:ERROR:\s*)?Failed (?:building wheel for|to build installable wheels for)\b", "Python package build failed"),
    rule("build.make", Cause.BUILD, 0.64, r"^\s*make(?:\[\d+\])?:\s*\*\*\*\s+(?:No rule to make target|missing separator)\b", "Make configuration or target failure"),
    rule("build.rust_summary", Cause.BUILD, 0.65, r"^\s*error:\s*could not compile\s+.+due to\s+\d+ previous errors?", "Cargo reported compilation failure", direct=False),
    rule("build.rolldown_resolve", Cause.BUILD, 0.94, r"^\s*(?:Error:\s*)?(?:\[vite\]\s*:?\s*)?(?:Rolldown|Rollup) failed to resolve import\s+\S", "Bundler could not resolve an import"),
    rule("build.bundler_missing_export", Cause.BUILD, 0.94, r"^\s*\[MISSING_EXPORT\]\s+.+?\s+is not exported by\s+\S", "Bundler reported a missing export"),
    rule("build.pnpm_release_age", Cause.BUILD, 0.94, r"^\s*(?:Error:\s*)?\[?ERR_PNPM_NO_MATURE_MATCHING_VERSION\b", "Dependency version rejected by release-age constraint"),
    rule("build.release_version_mismatch", Cause.BUILD, 0.90, r"^\s*(?:error:\s*)?version does not match (?:Cargo\.toml|package\.json|pyproject\.toml)\s*$", "Release version does not match package manifest"),
    rule("build.release_tag_missing", Cause.BUILD, 0.86, r"^\s*tag\s+\S+\s+doesn['’]t exist in the repo\s+\S+,\s*aborting due to --verify-tag flag", "Release packaging rejected a missing tag"),
    rule("build.python_package_failure", Cause.BUILD, 0.90, r"^\s*(?:error:\s*)?(?:Failed to build\s+`[^`]+`|The build backend returned an error)", "Python package build failed"),
    rule("build.artifact_missing", Cause.BUILD, 0.86, r"^\s*(?:sha(?:1|256|512)?sum|shasum):\s+[^\n]+\.(?:deb|rpm|whl|tar\.gz|zip):\s+No such file or directory\s*$", "Expected package artifact was missing"),
    # Explicit compatibility/packaging diagnostics, not generic task failures.
    rule("build.runtime_engine", Cause.BUILD, 0.92, r"^\s*(?:npm\s+(?:ERR!|error)\s+(?:code\s+)?EBADENGINE\b|\[?ERR_PNPM_UNSUPPORTED_ENGINE\b)", "Dependency requires an incompatible runtime version"),
    rule("build.service_api_version", Cause.BUILD, 0.90, r"^\s*(?:RestError:\s*)?The API version \d{4}-\d{2}-\d{2} is not supported by Azurite\b", "Test dependency has an incompatible API version"),
    # INFRA: require tool/service context; bare network and OOM messages are ambiguous.
    rule("infra.runner_lost", Cause.INFRA, 0.92, r"^\s*(?:the\s+)?(?:hosted\s+|self-hosted\s+)?runner\s+(?:has lost communication|lost communication|was disconnected|has received a shutdown signal|is not responding)\b", "CI runner communication or availability failure"),
    rule("infra.runner_provision", Cause.INFRA, 0.92, r"^\s*(?:failed to provision (?:a |the )?runner|runner provisioning failed)\b", "CI runner provisioning failure"),
    rule("infra.merge_conflict", Cause.INFRA, 0.94, r"^\s*(?:CONFLICT \((?:content|add/add|modify/delete|rename/rename|rename/delete|delete/modify)\):|Automatic merge failed; fix conflicts)", "Git merge conflict (dataset convention; not transient)"),
    rule("infra.runner_capacity", Cause.INFRA, 0.92, r"^\s*(?:Error:\s*)?(?:No hosted runner available|All eligible runners are busy|The hosted runner encountered an error|The runner has encountered an error)\b", "Runner availability or service failure"),
    rule("infra.package_network", Cause.INFRA, 0.87, r"^\s*(?:npm\s+(?:ERR!|error)\s+(?:code\s+)?(?:EAI_AGAIN|ECONNRESET|ETIMEDOUT|ENETUNREACH)\b|ERR_PNPM_FETCH_50[234]\b)", "Package manager reported a network or service failure"),
    rule("infra.git_network", Cause.INFRA, 0.87, r"^\s*fatal:\s+unable to access\s+.+(?:Could not resolve host|Failed to connect|Connection timed out|Connection reset|returned error:\s*50[234])\b", "Git remote connection or service failure"),
    rule("infra.service_limit", Cause.INFRA, 0.88, r"^\s*(?:Error:\s*)?(?:API rate limit exceeded|You have exceeded your (?:API |GitHub Actions )?rate limit|The job was not started because recent account payments have failed|The job was not started because a spending limit)\b", "External service quota or account limit"),
    rule("infra.service_http", Cause.INFRA, 0.85, r"^\s*(?:Error:\s*)?(?:GitHub API|GitHub Actions service|Docker Hub|npm registry|PyPI)\b.*(?:HTTP\s*50[234]\b|service unavailable|bad gateway|gateway timeout|too many requests)", "External CI service failure"),
    rule("infra.external_font_timeout", Cause.INFRA, 0.87, r"^\s*\[unocss\]\s+Fetch web fonts timeout\.?\s*$", "External font download timed out"),
    rule("infra.disconnected_hardware", Cause.INFRA, 0.90, r"^\s*RuntimeError:\s*libusb_[a-z_]+:\s*No such device\s*\(it may have been disconnected\)", "USB device disconnected or unavailable"),
    rule("infra.git_fetch_disconnect", Cause.INFRA, 0.89, r"^\s*fetch-pack:\s*unexpected disconnect while reading sideband packet\s*$", "Git fetch transport disconnected"),
    rule("infra.api_rate_limit", Cause.INFRA, 0.90, r"^\s*(?:(?:Unhandled error:\s*)?HttpError|RequestError \[HttpError\]):\s*API rate limit exceeded\b", "External API rate limit exceeded"),
    # FLAKY: explicit reports only. A timeout, generic retry, or failed test is not enough.
    rule("flaky.report", Cause.FLAKY, 0.88, r"^\s*(?:\[flaky\]\s+\S|(?:Detected|Identified)\s+(?:a\s+)?flaky tests?\b|Flaky test detected\b)", "Test runner explicitly reported flakiness"),
    rule("flaky.summary", Cause.FLAKY, 0.83, r"^\s*[1-9]\d* flaky(?: tests?)?\s*$", "Test runner reported flaky tests", direct=False),
)
# fmt: on


@dataclass(frozen=True, slots=True)
class DiagnosticMatch:
    rule: DiagnosisRule
    line_number: int
    text: str


# Matching-only normalization. Original evidence numbers are never changed.
_ANNOTATION = re.compile(r"^\s*(?:##\[error\]|::error(?:\s+[^:\n]+)?::)\s*")
_NON_DIAGNOSTIC = re.compile(r"^\s*(?:\$\s|\+\s|echo\s|printf\s|##\[group\]|::group::|Run\s)", re.I)
_TASK_PREFIX = re.compile(
    r"^\s*(?:\[\d+\]\s+|VERB:\s*\|\s*|\.\s+ci:[\w-]+:\s*|"
    r"(?:packages|apps)/[\w./@-]+\s+(?:build|test|lint|typecheck|astro):\s*|"
    r"\|\s+)",
    re.I,
)


def _normalize(content: str) -> str:
    content = normalize_line(content)
    # Prefixes may be nested (e.g. concurrent task + CI annotation).
    # Do not strip arbitrary text before a colon, paths or source locations.
    for _ in range(4):
        stripped = _ANNOTATION.sub("", content, count=1)
        stripped = _TASK_PREFIX.sub("", stripped, count=1)
        if stripped == content:
            break
        content = stripped
    return content


# Structured pytest-rerunfailures output: the same node is rerun, then passes.
# Generic FAILED -> PASSED without an explicit rerun is deliberately insufficient.
_PYTEST_RETRY = re.compile(
    r"^\s*(?P<node>\S+\.py::.+?)\s+(?P<status>RERUN|PASSED|FAILED|ERROR)"
    r"(?:\s+\[\s*\d+%\])?\s*$"
)
_PYTEST_FLAKY = rule(
    "flaky.pytest_rerun_passed",
    Cause.FLAKY,
    0.96,
    _PYTEST_RETRY.pattern,
    "pytest test passed after an explicit rerun",
)
_PERSISTENT_TEST_FAILURE = re.compile(
    r"^\s*(?:=+\s*)?(?:Test Files\s*:?\s*|Test Suites\s*:?\s*|Tests\s*:?\s*)?"
    r"[1-9]\d* (?:failed|errors?)\b",
    re.I,
)


# Contextual diagnostics for formats that do not identify their tool on each line.
# Context is taken only from the selected input; no synthetic evidence is created.
_PYTHON_STATIC_CONTEXT = re.compile(r"\b(?:lintrunner|pyright|mypy|basedpyright|pyrefly|pyre check)\b", re.I)
_PYTHON_MODULE_ATTRIBUTE = rule(
    "type.module_attribute",
    Cause.TYPE,
    0.85,
    r"^\s*No attribute `[^`]+` in module `[^`]+`\s*$",
    "Static checker reported a missing module attribute",
)
_RUSTUP_DOWNLOAD = rule(
    "infra.rustup_download",
    Cause.INFRA,
    0.88,
    r"^\s*error:\s*could not download file from ['\"]https?://[^'\"]+['\"]\s+to\s+['\"][^'\"]*\.rustup[/\\]",
    "Rust toolchain download failed due to a connection error",
)
_BROWSER_DOWNLOAD = rule(
    "infra.external_download_failure",
    Cause.INFRA,
    0.85,
    r"^\s*Error:\s*(?:Download failed:\s*(?:server closed connection|connection reset|connection timed out)\.?\s+URL:\s*https?://\S+|getaddrinfo\s+(?:ENOTFOUND|EAI_AGAIN)\s+\S+)\s*$",
    "Browser installation failed after an external connection error",
)
_BROWSER_INSTALL_FAILED = re.compile(r"^\s*(?:Error:\s*)?Failed to install browsers\s*$", re.I)
_NETWORK_CAUSE = re.compile(
    r"^\s*(?:\d+:\s*)?(?:tcp connect error|Connection timed out\b|"
    r"Could not resolve host\b|Connection reset\b)",
    re.I,
)
_PRETTIER_COMMAND = re.compile(r"^\s*\$\s*(?:(?:yarn|pnpm|npx)\s+)?prettier\s+.*--(?:list-different|check)\b", re.I)
_PRETTIER_PATH = rule(
    "lint.prettier_list_different",
    Cause.LINT,
    0.90,
    r"^\s*(?:[\w.@-]+[/\\])*[\w.@-]+\.(?:[cm]?[jt]sx?|css|scss|json|md|html|ya?ml|vue|svelte)\s*$",
    "Prettier check listed a file with formatting differences",
)
_PRETTIER_EXIT = re.compile(r"^\s*(?:error\s+)?Command failed with exit code 1\.?\s*$", re.I)


# The first line is the diagnostic anchor; the second supplies tool context.
# Limit the original-line distance to avoid combining unrelated compressed blocks.
_CONTEXT_PAIRS: tuple[tuple[DiagnosisRule, re.Pattern[str], int], ...] = (
    (
        rule(
            "build.tool_runtime_api",
            Cause.BUILD,
            0.88,
            r"^\s*TypeError:\s*(?:Map|Object)\.groupBy is not a function\b",
            "Tool execution failed because a runtime API was unavailable",
        ),
        re.compile(r"^\s*(?:❯|at\b).*\bnode_modules[/\\].*\bvitest[/\\]dist[/\\]", re.I),
        8,
    ),
    (
        rule(
            "build.tool_version_check",
            Cause.BUILD,
            0.85,
            r"^\s*at assertWranglerVersion\s*\([^\n]*@cloudflare[/\\]vite-plugin[/\\]dist[/\\]",
            "Build tool version check failed (exact mismatch not visible)",
        ),
        re.compile(r"^\s*\[ERR_PNPM_RECURSIVE_RUN_FIRST_FAIL\].*:\s*`astro sync`\s*$", re.I),
        12,
    ),
    (
        rule(
            "build.pytest_collection_import",
            Cause.BUILD,
            0.88,
            r"^\s*E\s+(?:ImportError:\s*cannot import name\b|ModuleNotFoundError:\s*No module named\b)",
            "Test collection failed because a required import was unavailable",
        ),
        re.compile(r"^\s*(?:_+\s*ERROR collecting\b|ImportError while importing test module\b)", re.I),
        35,
    ),
    (
        rule(
            "infra.github_credentials",
            Cause.INFRA,
            0.89,
            r'^\s*\{\s*"message"\s*:\s*"Bad credentials".*"status"\s*:\s*"?401"?\s*\}',
            "External GitHub API rejected credentials",
        ),
        re.compile(r"^\s*Error:\s*Fetched data from GitHub has missing data\b", re.I),
        5,
    ),
    (
        rule(
            "infra.github_query",
            Cause.INFRA,
            0.85,
            r'^\s*"message"\s*:\s*"Something went wrong while executing your query\b',
            "GitHub API reported an internal query failure",
        ),
        re.compile(r"^\s*Error:\s*Fetched data from GitHub returned errors\b", re.I),
        8,
    ),
    (
        rule(
            "infra.python_http_limit",
            Cause.INFRA,
            0.88,
            r"^\s*(?:E\s+)?urllib\.error\.HTTPError:\s*HTTP Error 429:\s*Too Many Requests\b",
            "HTTP client hit a rate limit",
        ),
        re.compile(r"^\s*(?:https?://[^/\s]+/|File .*[/\\]urllib[/\\]request\.py\b)", re.I),
        40,
    ),
    (
        rule(
            "infra.device_missing",
            Cause.INFRA,
            0.89,
            r"^\s*(?:\|\s*)?(?:E\s+)?FileNotFoundError:\s*\[Errno 2\]\s*No such file or directory:\s*['\"](?:/dev/nvidiactl|/dev/kfd)['\"]",
            "Required GPU device node was unavailable",
        ),
        re.compile(r"^\s*(?:\|\s*)?(?:ExceptionGroup:\s*No interface for\b|RuntimeError:\s*no target for\b)", re.I),
        100,
    ),
)

# A failed-test header is not sufficient when the only visible mechanism is
# an unexplained timeout, worker crash, or failure of a test environment to start.
_AMBIGUOUS_TEST = re.compile(
    r"^\s*(?:E\s+)?(?:Error:\s*)?(?:TimeoutError\b|Test timed out\b|"
    r"Timeout waiting for\b|Log stream ended and message .+ was not received\b|"
    r"Fatal Python error:\s*Segmentation fault\b)|"
    r"^\s*FAILED\s+\S+\.py::.+?\s+-\s+worker ['\"]?\w+['\"]? crashed while running\b",
    re.I,
)


def _context_matches(lines: Sequence[LogLine]) -> list[DiagnosticMatch]:
    normalized = [(line, _normalize(line.content)) for line in lines]
    result: list[DiagnosticMatch] = []
    # Download retries are not themselves a terminal infrastructure failure.
    # Require a later installer failure, within the same local log region.
    for index, (line, text) in enumerate(normalized):
        if not _BROWSER_DOWNLOAD.pattern.search(text):
            continue
        for final_line, final_text in normalized[index + 1 : index + 81]:
            if final_line.line_number - line.line_number > 80:
                break
            if _BROWSER_INSTALL_FAILED.fullmatch(final_text):
                result.append(DiagnosticMatch(_BROWSER_DOWNLOAD, line.line_number, text))
                break
    # Require explicit tool context for this relatively ambiguous message.
    if any(_PYTHON_STATIC_CONTEXT.search(text) for _, text in normalized):
        result.extend(
            DiagnosticMatch(_PYTHON_MODULE_ATTRIBUTE, line.line_number, text)
            for line, text in normalized
            if _PYTHON_MODULE_ATTRIBUTE.pattern.search(text)
        )
    # Require a nearby connection cause, not just a failed download or generic timeout.
    for index, (line, text) in enumerate(normalized):
        if _RUSTUP_DOWNLOAD.pattern.search(text):
            for cause_line, cause_text in normalized[index + 1 : index + 12]:
                if cause_line.line_number - line.line_number > 15:
                    break
                if _NETWORK_CAUSE.search(cause_text):
                    result.extend(
                        (
                            DiagnosticMatch(_RUSTUP_DOWNLOAD, line.line_number, text),
                            DiagnosticMatch(_RUSTUP_DOWNLOAD, cause_line.line_number, cause_text),
                        )
                    )
                    break
        if not _PRETTIER_COMMAND.search(text):
            continue
        # A check command followed by file paths and exit 1 identifies a format
        # difference. Do not treat command text or a lone path as a violation.
        paths: list[tuple[LogLine, str]] = []
        for next_line, next_text in normalized[index + 1 : index + 42]:
            if next_line.line_number - line.line_number > 42:
                break
            if _PRETTIER_PATH.pattern.fullmatch(next_text):
                paths.append((next_line, next_text))
            elif _PRETTIER_EXIT.fullmatch(next_text):
                if paths:
                    result.extend(
                        DiagnosticMatch(_PRETTIER_PATH, path_line.line_number, path_text)
                        for path_line, path_text in paths
                    )
                break
            elif next_text.strip():
                break
    for diagnostic_rule, context_pattern, distance in _CONTEXT_PAIRS:
        for index, (line, text) in enumerate(normalized):
            if not diagnostic_rule.pattern.search(text) or _NON_DIAGNOSTIC.match(text):
                continue
            for other_line, other_text in normalized[max(0, index - distance) : index + distance + 1]:
                if other_line.line_number == line.line_number:
                    continue
                if abs(other_line.line_number - line.line_number) > distance:
                    continue
                if context_pattern.search(other_text):
                    result.extend(
                        (
                            DiagnosticMatch(diagnostic_rule, line.line_number, text),
                            DiagnosticMatch(diagnostic_rule, other_line.line_number, other_text),
                        )
                    )
                    break
    return result


class RuleBasedDiagnoser(Classifier):
    """Rank direct evidence first, then strongest evidence, without choosing actions."""

    def __init__(self, min_strength: float = 0.60, min_margin: float = 0.01) -> None:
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
            _report_cause(Cause.UNKNOWN, lines, reason="no_matches")
            return self._unknown(())

        # Apply the diagnostic floor before ranking; weak direct matches must
        # not suppress stronger indirect evidence that passes the floor.
        eligible = [m for m in matches if m.rule.strength >= self.min_strength]
        if not eligible:
            _report_cause(Cause.UNKNOWN, lines, reason="low_strength")
            return self._unknown(matches)

        grouped: dict[Cause, list[DiagnosticMatch]] = {}
        for match in eligible:
            grouped.setdefault(match.rule.cause, []).append(match)

        # Max, not sum: repeated lines cannot inflate scores. Direct evidence
        # wins over a phase summary; compare margins only within the same tier.
        def anchor_key(m: DiagnosticMatch) -> tuple[bool, float, int]:
            return m.rule.direct, m.rule.strength, -m.line_number

        anchors = sorted(
            (max(group, key=anchor_key) for group in grouped.values()),
            key=anchor_key,
            reverse=True,
        )
        strongest = anchors[0]
        score = strongest.rule.strength
        winner = grouped[strongest.rule.cause]

        if len(anchors) > 1 and anchors[1].rule.direct == strongest.rule.direct:
            margin = score - anchors[1].rule.strength
            if math.isclose(margin, 0.0, abs_tol=1e-9):
                _report_cause(Cause.UNKNOWN, lines, reason="exact_tie")
                return self._unknown(matches)
            if margin < self.min_margin and not math.isclose(margin, self.min_margin, abs_tol=1e-9):
                _report_cause(Cause.UNKNOWN, lines, reason="insufficient_margin")
                return self._unknown(matches)

        # An infrastructure failure can explain a failed phase. Only strong,
        # direct evidence of a conflicting code/lint failure blocks diagnosis.
        if strongest.rule.cause == Cause.INFRA and any(
            m.rule.cause in {Cause.TEST, Cause.TYPE, Cause.BUILD, Cause.LINT}
            and m.rule.direct
            and m.rule.strength >= 0.80
            for m in matches
        ):
            _report_cause(Cause.UNKNOWN, lines, reason="infra_conflict")
            return self._unknown(matches)

        # A reported flaky test may coexist with a persistent failure elsewhere.
        # Do not let flakiness hide an explicit failed-run summary or another
        # strong direct non-test cause. This is diagnostic abstention, not retry.
        if strongest.rule.cause == Cause.FLAKY and (
            any(_PERSISTENT_TEST_FAILURE.search(_normalize(line.content)) for line in lines)
            or any(
                (status := _PYTEST_RETRY.fullmatch(_normalize(line.content))) is not None
                and status.group("status") in {"FAILED", "ERROR"}
                for line in lines
            )
            or any(
                m.rule.cause in {Cause.BUILD, Cause.TYPE, Cause.LINT, Cause.INFRA}
                and m.rule.direct
                and m.rule.strength >= 0.80
                for m in matches
            )
        ):
            _report_cause(Cause.UNKNOWN, lines, reason="flaky_conflict")
            return self._unknown(matches)

        if (
            strongest.rule.cause == Cause.TEST
            and not strongest.rule.direct
            and score < 0.80
            and any(_AMBIGUOUS_TEST.search(_normalize(line.content)) for line in lines)
        ):
            _report_cause(Cause.UNKNOWN, lines, reason="ambiguous_test_failure")
            return self._unknown(matches)

        root_cause = None
        if strongest.rule.direct:
            diagnostic = strongest
            if not strongest.rule.pattern.search(strongest.text):
                diagnostic = next(
                    (m for m in winner if m.rule == strongest.rule and m.rule.pattern.search(m.text)),
                    strongest,
                )
            root_cause = f"{strongest.rule.description}: {diagnostic.text.strip()}"[:500]

        _report_cause(strongest.rule.cause, lines, rule_id=strongest.rule.id)

        return Diagnosis(
            cause=strongest.rule.cause,
            confidence=score,  # Heuristic diagnostic strength, not probability of a successful action.
            evidence_lines=self._evidence(winner),
            root_cause=root_cause,
            proposed_action=None,  # DecisionPolicy owns operational authorization.
        )

    @staticmethod
    def _match(lines: Sequence[LogLine]) -> list[DiagnosticMatch]:
        matches: list[DiagnosticMatch] = []
        reruns: dict[str, LogLine] = {}
        # Compression should retain original order; sort explicitly for sequences.
        ordered_lines = sorted(lines, key=lambda item: item.line_number)
        for line in ordered_lines:
            text = _normalize(line.content)
            if _NON_DIAGNOSTIC.match(text):
                continue
            for diagnostic_rule in DIAGNOSIS_RULES:
                if diagnostic_rule.pattern.search(text):
                    matches.append(DiagnosticMatch(diagnostic_rule, line.line_number, text))

            retry = _PYTEST_RETRY.fullmatch(text)
            if retry:
                node, status = retry.group("node", "status")
                if status == "RERUN":
                    reruns[node] = line
                elif status == "PASSED" and node in reruns:
                    earlier = reruns.pop(node)
                    matches.extend(
                        (
                            DiagnosticMatch(_PYTEST_FLAKY, earlier.line_number, _normalize(earlier.content)),
                            DiagnosticMatch(_PYTEST_FLAKY, line.line_number, text),
                        )
                    )
                elif status in {"FAILED", "ERROR"}:
                    reruns.pop(node, None)
        matches.extend(_context_matches(ordered_lines))
        return matches

    @staticmethod
    def _evidence(matches: Sequence[DiagnosticMatch]) -> list[int]:
        ranked = sorted(matches, key=lambda m: (not m.rule.direct, -m.rule.strength, m.line_number))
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
