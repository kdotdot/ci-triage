"""Seed diagnostic retrieval rules for CI logs (Python standard library only).

Weights express retrieval priority, not probability, cause or action.
Run on single normalized lines (without original line number or timestamp).
Catalog based on tool formats; validate and extend using TRAIN only.
"""

from dataclasses import dataclass
import re


@dataclass(frozen=True, slots=True)
class Rule:
    id: str
    family: str
    weight: float
    pattern: re.Pattern[str]


def rule(id: str, family: str, weight: float, pattern: str, flags: int = re.IGNORECASE) -> Rule:
    return Rule(id, family, weight, re.compile(pattern, flags))


# Families identify tools or signal types; they are NOT Cause labels.
DIAGNOSTIC_PATTERNS: tuple[Rule, ...] = (
    # TypeScript / JavaScript
    rule("ts.compiler", "typescript", 1.00, r"\berror\s+TS\d{4,5}\s*:"),
    rule(
        "ts.esbuild",
        "typescript",
        0.90,
        r"\[ERROR\]\s+\S|\bTransform failed with [1-9]\d* errors?\b",
    ),
    rule(
        "ts.vite_rollup",
        "typescript",
        0.90,
        r"\b(?:RollupError|ViteError)\s*:|\[vite:[^\]\n]+\]\s*(?:Error\b|Failed\b|Could not\b)|\bFailed to resolve import\b",
    ),
    rule(
        "ts.module",
        "typescript",
        0.95,
        r"\b(?:ERR_MODULE_NOT_FOUND|MODULE_NOT_FOUND|ERR_REQUIRE_ESM|ERR_PACKAGE_PATH_NOT_EXPORTED)\b|\bCannot find (?:module|package)\b",
    ),
    rule(
        "ts.runtime",
        "typescript",
        0.95,
        r"^\s*(?:Uncaught\s+)?(?:TypeError|ReferenceError|SyntaxError|RangeError|AggregateError)\s*:\s*\S",
    ),
    rule(
        "ts.test_failure",
        "typescript",
        0.85,
        r"^\s*(?:FAIL\s+\S|[×✗]\s+\S)|\b(?:Unhandled Rejection|Uncaught Exception)\b",
    ),
    # Node package managers
    rule("node.pnpm", "dependency", 0.95, r"\bERR_PNPM_[A-Z0-9_]+\b"),
    rule(
        "node.npm_code",
        "dependency",
        0.95,
        r"^\s*npm\s+(?:ERR!|error)\s+(?:code\s+)?(?:ERESOLVE|EINTEGRITY|ENOTFOUND|ETARGET|E401|E403|E404|EACCES|ECONNRESET|ETIMEDOUT|ENOENT)\b",
    ),
    rule(
        "node.lockfile",
        "dependency",
        1.00,
        r"\b(?:lockfile|lock file|package-lock\.json)\b.{0,160}\b(?:out of date|outdated|not in sync|inconsistent|needs? to be updated|would have been modified)\b|\b(?:npm ci|frozen-lockfile)\b.{0,160}\b(?:can only install|cannot install|lockfile)\b",
    ),
    rule(
        "node.resolve",
        "dependency",
        0.95,
        r"\b(?:unable to resolve dependency tree|conflicting peer dependency|No matching version found|Could not resolve dependency)\b",
    ),
    rule("node.npm_error", "dependency", 0.70, r"^\s*npm\s+(?:ERR!|error)\s+\S"),
    rule(
        "node.lifecycle",
        "dependency",
        0.35,
        r"^\s*(?:ELIFECYCLE\b|ERR_PNPM_RECURSIVE_RUN_FIRST_FAIL\b)|\bCommand failed with exit code [1-9]\d*\b",
    ),
    rule(
        "node.yarn",
        "dependency",
        0.85,
        r"^\s*(?:➤\s*)?YN(?:0001|0009|0018|0028|0035|0041|0060):\s*\S",
    ),
    # APT / Debian / Ubuntu package management
    rule(
        "apt.package_unavailable",
        "dependency",
        0.95,
        r"^\s*E:\s*(?:Package .+ has no installation candidate|Unable to locate package|Version .+ for .+ was not found)",
    ),
    rule(
        "apt.dependencies",
        "dependency",
        0.95,
        r"^\s*E:\s*(?:Unable to correct problems|Unmet dependencies|Held broken packages)",
    ),
    rule(
        "apt.fetch",
        "dependency",
        0.90,
        r"^\s*E:\s*(?:Failed to fetch|Unable to fetch some archives|The repository .+ is not signed)",
    ),
    rule("apt.error", "dependency", 0.70, r"^\s*E:\s+\S"),
    rule("apt.warning", "dependency", 0.30, r"^\s*W:\s+\S"),
    # Rust / Cargo
    rule("rust.compiler", "rust", 1.00, r"^\s*error\[E\d{4}\]\s*:"),
    rule("rust.panic", "rust", 0.95, r"\bthread\s+['\"][^'\"\n]+['\"]\s+panicked\s+at\b"),
    rule(
        "rust.test_failure",
        "rust",
        0.85,
        r"^\s*test\s+\S.{0,400}\s+\.\.\.\s+FAILED\s*$|^\s*----\s+\S.{0,300}\s+stdout\s+----\s*$",
    ),
    rule("rust.test_summary", "rust", 0.55, r"^\s*test result:\s*FAILED\b|^\s*failures:\s*$"),
    rule(
        "rust.cargo_dependency",
        "rust",
        0.95,
        r"^\s*error:\s*(?:failed to select a version|failed to get\b|no matching package named|failed to load source for dependency|failed to download|failed to update|failed to fetch)\b",
    ),
    rule("rust.build_script", "rust", 0.80, r"^\s*error:\s*failed to run custom build command\b"),
    rule(
        "rust.cargo_terminal",
        "rust",
        0.35,
        r"^\s*error:\s*(?:could not compile|test failed, to rerun|aborting due to)\b",
    ),
    # Python / PyTorch / pytest
    rule(
        "py.exception",
        "python",
        0.95,
        r"^\s*(?:[E>]\s+)?(?:[\w]+\.)*(?:AssertionError|AttributeError|ImportError|ModuleNotFoundError|NameError|TypeError|ValueError|KeyError|IndexError|RuntimeError|SyntaxError|IndentationError|MemoryError|OSError|FileNotFoundError|PermissionError|TimeoutError|ConnectionError|NotImplementedError|RecursionError|ZeroDivisionError|SystemError|OverflowError|UnicodeDecodeError|[A-Z]\w*(?:Error|Exception))\s*:\s*\S",
    ),
    rule(
        "py.traceback",
        "python",
        0.85,
        r"^\s*(?:\|\s*)?(?:Exception Group )?Traceback \(most recent call last\):",
    ),
    rule(
        "py.pytest_failure",
        "python",
        0.90,
        r"^\s*FAILED\s+\S+::\S|^\s*ERROR\s+\S+::\S|\bERROR (?:at setup|at teardown|collecting)\b",
    ),
    rule(
        "py.pytest_assert",
        "python",
        0.95,
        r"^\s*E\s+(?:assert\b|AssertionError\b)|\b(?:Arrays|Tensors|Scalars) are not (?:equal|close)\b",
    ),
    rule(
        "py.unittest",
        "python",
        0.85,
        r"^\s*(?:FAIL|ERROR):\s+test\S*\s*\(|^\s*FAILED\s*\((?:failures|errors)=[1-9]\d*",
    ),
    rule("py.mypy", "python", 1.00, r"\.pyi?:\d+(?::\d+)?:\s*error:\s*\S"),
    rule("py.pyright", "python", 0.95, r"\.pyi?:\d+:\d+\s*-\s*error:\s*\S|\(report[A-Z]\w+\)\s*$"),
    rule(
        "py.pip_resolve",
        "dependency",
        0.95,
        r"\b(?:ResolutionImpossible|No matching distribution found|Could not find a version that satisfies the requirement|externally-managed-environment)\b",
    ),
    rule(
        "py.pip_build",
        "dependency",
        0.80,
        r"\b(?:Failed building wheel|Could not build wheels|subprocess-exited-with-error|Failed to build installable wheels)\b",
    ),
    rule(
        "py.torch_assert",
        "python",
        0.95,
        r"\b(?:INTERNAL ASSERT FAILED|TorchRuntimeError|BackendCompilerFailed|DistBackendError)\b",
    ),
    # C / C++ / compiler / linker
    rule("cpp.compiler_location", "cpp", 1.00, r":\d+(?::\d+)?:\s*(?:fatal\s+)?error:\s*\S"),
    rule("cpp.msvc", "cpp", 1.00, r"\b(?:fatal\s+)?error\s+(?:C|LNK)\d{4}\s*:"),
    rule(
        "cpp.linker_symbol",
        "cpp",
        0.95,
        r"\b(?:undefined reference to|undefined symbols? for architecture|unresolved external symbol|multiple definition of|duplicate symbol|cannot find -l\S+)\b",
    ),
    rule(
        "cpp.compiler_internal",
        "cpp",
        0.95,
        r"\b(?:internal compiler error|LLVM ERROR:|PLEASE submit a bug report)\b",
    ),
    rule(
        "cpp.compiler_driver",
        "cpp",
        0.85,
        r"^\s*(?:clang(?:\+\+)?|gcc|g\+\+|cc1(?:plus)?|collect2|ld(?:\.lld)?|lld-link):\s*(?:fatal\s+)?error:\s*\S",
    ),
    rule(
        "cpp.sanitizer",
        "cpp",
        1.00,
        r"\b(?:ERROR:\s*(?:AddressSanitizer|LeakSanitizer|ThreadSanitizer|MemorySanitizer)|WARNING:\s*ThreadSanitizer|UndefinedBehaviorSanitizer:|runtime error:\s*\S)",
    ),
    rule("cpp.gtest", "cpp", 0.90, r"^\s*\[\s*FAILED\s*\]\s+\S|:\d+:\s*Failure\s*$"),
    rule(
        "cpp.ctest",
        "cpp",
        0.80,
        r"^\s*\d+/\d+\s+Test\s+#\d+:.*\*\*\*(?:Failed|Exception|Timeout|Not Run)|^\s*The following tests FAILED:",
    ),
    # CUDA / GPU (not necessarily external infrastructure failures)
    rule(
        "cuda.compiler",
        "cuda",
        1.00,
        r"\b(?:nvcc|ptxas|nvlink)\s+(?:fatal|error)\s*:|\.cu\(\d+\):\s*error(?:\s*#\d+)?\s*:",
    ),
    rule(
        "cuda.runtime",
        "cuda",
        1.00,
        r"\bCUDA (?:error|driver error|runtime error)\s*[:(]|\bcudaError[A-Z]\w*\b|\b(?:CUDA out of memory|CUDA_ERROR_[A-Z_]+|CUBLAS_STATUS_(?!SUCCESS\b)[A-Z_]+|CUDNN_STATUS_(?!SUCCESS\b)[A-Z_]+|NCCL error)\b",
    ),
    rule("cuda.nccl_warning", "cuda", 0.55, r"\bNCCL WARN\b"),
    rule(
        "cuda.kernel",
        "cuda",
        0.95,
        r"\b(?:device-side assert triggered|illegal memory access|no kernel image is available|invalid device function|misaligned address|too many resources requested for launch|unspecified launch failure)\b",
    ),
    rule(
        "cuda.environment",
        "cuda",
        0.95,
        r"\b(?:CUDA driver version is insufficient|Found no NVIDIA driver|CUDA_HOME environment variable is not set|Failed to initialize NVML|CUDA driver initialization failed|NVIDIA-SMI has failed)\b",
    ),
    rule(
        "cuda.sanitizer",
        "cuda",
        0.95,
        r"^\s*=========\s*(?:Invalid (?:__global__|__shared__|__local__)?\s*(?:read|write)|Race reported|Uninitialized|Program hit).*",
    ),
    # Build orchestration and dependency acquisition
    rule("build.cmake", "build", 0.90, r"^\s*CMake Error(?:\s+at\s+[^\n]+|\s+in\s+[^\n]+)?\s*:"),
    rule(
        "build.cmake_dependency",
        "build",
        0.95,
        r"\b(?:(?-i:Could NOT find)\b|Could not find a package configuration file|No CMAKE_\w+_COMPILER could be found)\b",
    ),
    rule("build.ninja_error", "build", 0.90, r"^\s*ninja:\s*error:\s*\S"),
    rule("build.ninja_target", "build", 0.55, r"^\s*FAILED:\s+\S"),
    rule(
        "build.ninja_terminal", "build", 0.30, r"^\s*ninja:\s*build stopped:\s*subcommand failed\b"
    ),
    rule("build.make", "build", 0.45, r"^\s*(?:g?make)(?:\[\d+\])?:\s*\*\*\*\s+\S"),
    rule(
        "build.bazel",
        "build",
        0.85,
        r"^\s*ERROR:\s+[^\n]+:\d+(?::\d+)?:\s*\S|^\s*ERROR:\s+(?:Analysis of target|BUILD file not found)\b",
    ),
    rule(
        "build.git",
        "build",
        0.90,
        r"^\s*fatal:\s*(?:unable to access|could not read|repository .* not found|Authentication failed|not a git repository|reference is not a tree|early EOF|the remote end hung up)\b",
    ),
    rule(
        "build.patch",
        "build",
        0.85,
        r"\b(?:patch does not apply|patch failed:|CONFLICT \(content\)|cannot apply binary patch)\b",
    ),
    # Linters / formatters
    rule(
        "lint.prettier",
        "lint",
        0.95,
        r"\bCode style issues found\b|\bRun Prettier with --write to fix\b",
    ),
    rule(
        "lint.eslint",
        "lint",
        0.90,
        r"^\s*\d+:\d+\s+error\s+\S|\bESLint couldn.t find\b|\bESLint:\s+\S",
    ),
    rule("lint.eslint_summary", "lint", 0.55, r"\b[1-9]\d* problems?\s*\([1-9]\d* errors?\b"),
    rule(
        "lint.ruff_flake8",
        "lint",
        0.90,
        r"\.pyi?:\d+:\d+:?\s+[A-Z]{1,5}\d{2,4}\s+\S|^\s*(?:F401|F821|E501|I001|UP\d{3}|B\d{3}|RUF\d{3})\s+\S",
    ),
    rule(
        "lint.clippy",
        "lint",
        0.95,
        r"^\s*(?:error|warning):.*\bclippy::[a-z_][a-z0-9_]*\b|^\s*=\s*(?:note|help):.*\bclippy::[a-z_][a-z0-9_]*\b",
    ),
    rule(
        "lint.format",
        "lint",
        0.90,
        r"^\s*(?:would reformat\s+\S|would format:\s*\S|Diff in .+\.rs:\d+:)|\b[1-9]\d* files? would be reformatted\b|\bcode is not formatted\b",
    ),
    rule(
        "lint.clang_format",
        "lint",
        0.95,
        r"\bcode should be clang-formatted\b|\[-Wclang-format-violations\]",
    ),
    rule("lint.summary", "lint", 0.55, r"^\s*Found\s+[1-9]\d*\s+errors?\b"),
    # GitHub Actions / operating system / network
    rule(
        "gha.runner",
        "github_actions",
        0.95,
        r"\b(?:runner has received a shutdown signal|runner lost communication|runner has lost communication|runner is not responding|runner was disconnected|runner was terminated|failed to provision (?:a )?runner)\b",
    ),
    rule(
        "gha.permissions",
        "github_actions",
        0.95,
        r"\b(?:Resource not accessible by integration|Bad credentials|Authentication failed|Permission denied|Access denied|insufficient permissions|repository not found)\b",
    ),
    rule(
        "gha.actions_config",
        "github_actions",
        0.90,
        r"\b(?:Unable to resolve action|Unable to download action|Unable to locate executable file|Unrecognized named-value|Unexpected value)\b",
    ),
    rule(
        "gha.quota",
        "github_actions",
        0.95,
        r"\b(?:API rate limit exceeded|secondary rate limit|artifact storage quota|quota has been exceeded|rate limit exceeded|Too Many Requests)\b",
    ),
    rule(
        "gha.cancel",
        "github_actions",
        0.70,
        r"\b(?:The operation was canceled|The operation was cancelled|The job has exceeded the maximum execution time|The action has timed out|job was cancelled|job was canceled)\b",
    ),
    rule(
        "gha.annotation_error",
        "github_actions",
        0.70,
        r"^\s*(?:##\[error\]|::error(?:\s+[^:\n]+)?::)\s*\S",
    ),
    rule(
        "gha.annotation_warning",
        "github_actions",
        0.35,
        r"^\s*(?:##\[warning\]|::warning(?:\s+[^:\n]+)?::)\s*\S",
    ),
    rule(
        "os.resources",
        "system",
        0.95,
        r"\b(?:No space left on device|Disk quota exceeded|Cannot allocate memory|Out of memory|OOMKilled|Too many open files|Read-only file system)\b",
    ),
    rule(
        "os.crash",
        "system",
        0.95,
        r"\b(?:Segmentation fault|Illegal instruction|Bus error|core dumped|SIGSEGV|SIGABRT|SIGILL|SIGBUS|SIGKILL|SIGTERM)\b",
    ),
    rule(
        "os.command",
        "system",
        0.90,
        r"\b(?:command not found|No such file or directory|Exec format error|cannot execute binary file)\b",
    ),
    rule(
        "network.code",
        "network",
        0.95,
        r"\b(?:ECONNRESET|ECONNREFUSED|ETIMEDOUT|ENOTFOUND|EAI_AGAIN|ENETUNREACH|EHOSTUNREACH|CERT_HAS_EXPIRED|SELF_SIGNED_CERT_IN_CHAIN)\b",
    ),
    rule(
        "network.transport",
        "network",
        0.95,
        r"\b(?:Connection reset by peer|Connection refused|Could not resolve host|Temporary failure in name resolution|TLS handshake timeout|certificate verify failed|SSL certificate problem|Network is unreachable)\b",
    ),
    rule(
        "network.http",
        "network",
        0.85,
        r"\b(?:HTTP(?:/[\d.]+)?(?:\s+status)?|status(?:\s+code)?|response(?:\s+code)?)\s*[:=]?\s*(?:401|403|404|408|429|500|502|503|504)\b|\b(?:503 Service Unavailable|502 Bad Gateway|504 Gateway Timeout|429 Too Many Requests)\b",
    ),
    # Cross-ecosystem signals
    rule(
        "general.assertion",
        "general",
        0.95,
        r"\b(?:AssertionError\s*:|assertion failed\b|assertion .{1,160} failed\b|assertion failure\b)",
    ),
    rule(
        "general.timeout",
        "general",
        0.75,
        r"\b(?:timed out|timeout exceeded|deadline exceeded|TimeoutError|test timeout)\b",
    ),
    rule(
        "general.retry",
        "general",
        0.50,
        r"\b(?:retrying|retry attempt\s+\d+|flaky test|intermittent failure|rerunning failed tests)\b",
    ),
    rule(
        "general.fatal", "general", 0.85, r"^\s*(?:fatal(?:\s+error)?|panic|FATAL ERROR)\s*:\s*\S"
    ),
    rule("general.error", "general", 0.70, r"^\s*(?:error|\[error\]|exception)\s*:\s*\S"),
    rule("general.failed", "general", 0.55, r"^\s*(?:FAILED|FAILURE|FAIL)\s*[: ]\s*\S"),
    rule("general.warning", "general", 0.30, r"^\s*(?:warning|\[warn\]|\[warning\])\s*[: ]\s*\S"),
    rule(
        "general.exit",
        "general",
        0.20,
        r"\b(?:Process (?:completed|exited) with exit code|exit status|exit code)\s*[:=]?\s*[1-9]\d*\b",
    ),
)

# Entire-line generic wrappers must not inherit a high error/annotation score.
# Keep them as context; an extra concrete diagnostic on the same line is not suppressed.
TERMINAL_WRAPPER = re.compile(
    r"^\s*(?:(?:##\[error\]|::error::|error:)\s*)?"
    r"(?:Process (?:completed|exited) with exit code\s+[1-9]\d*|"
    r"Command failed with exit code\s+[1-9]\d*|"
    r"ELIFECYCLE\s+Command failed(?: with exit code\s+[1-9]\d*)?)\.?\s*$",
    re.I,
)

# Structural signals are not diagnostic anchors. Use to identify scope or expand context.
CONTEXT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("gha.group_start", re.compile(r"^\s*(?:##\[group\]|::group::)")),
    ("gha.group_end", re.compile(r"^\s*(?:##\[endgroup\]|::endgroup::)")),
    ("gha.run", re.compile(r"^\s*(?:##\[group\])?Run\s+\S")),
    ("rust.source", re.compile(r"^\s*-->\s+.+:\d+:\d+")),
    ("python.frame", re.compile(r'^\s*File "[^"]+", line \d+')),
    (
        "test.expected_actual",
        re.compile(r"^\s*(?:Expected|Received|Actual|E\s+\+|E\s+-)\s*[: ]", re.I),
    ),
    ("test.summary", re.compile(r"\b\d+\s+(?:passed|failed|skipped|xfailed|xpassed)\b", re.I)),
    (
        "recovery",
        re.compile(
            r"\b(?:download completed successfully|retry succeeded|connection restored|recovered successfully)\b",
            re.I,
        ),
    ),
    (
        "build.command",
        re.compile(
            r"^\s*(?:\$\s+|\+\s+)(?:cargo|rustc|pnpm|npm|yarn|pytest|python|cmake|ninja|make|nvcc|gcc|clang|ruff|mypy|tsc|vitest)\b",
            re.I,
        ),
    ),
)


def match_diagnostics(line: str) -> tuple[Rule, ...]:
    """Return all matching retrieval rules, in catalog order."""
    if TERMINAL_WRAPPER.fullmatch(line):
        return (next(r for r in DIAGNOSTIC_PATTERNS if r.id == "general.exit"),)
    matches = tuple(r for r in DIAGNOSTIC_PATTERNS if r.pattern.search(line))
    # The pnpm generic code also matches lifecycle wrappers: suppress only that overlap.
    if any(r.id == "node.lifecycle" for r in matches) and re.search(
        r"\bERR_PNPM_RECURSIVE_RUN_FIRST_FAIL\b", line
    ):
        matches = tuple(r for r in matches if r.id != "node.pnpm")
    fallback_ids = {"general.error", "general.failed", "general.fatal", "general.warning"}
    if any(r.family != "general" for r in matches):
        matches = tuple(r for r in matches if r.id not in fallback_ids)
    return matches


def line_relevance(line: str) -> float:
    return max((r.weight for r in match_diagnostics(line)), default=0.0)


def relevance(block: str) -> float:
    """R(b): maximum line relevance, not sum; physical LF lines."""
    return max((line_relevance(line) for line in block.split("\n")), default=0.0)
