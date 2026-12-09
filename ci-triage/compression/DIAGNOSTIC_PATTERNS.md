# Catálogo de patrones diagnósticos (v0)

Referencia de `diagnostic_patterns.py`, sincronizada con el módulo actual. Contiene **87 reglas diagnósticas ponderadas y 9 patrones estructurales**. Incluye las cinco reglas añadidas para APT (Debian/Ubuntu).

El catálogo inicial se diseñó a partir de formatos conocidos de herramientas. Los pesos son heurísticos y no representan probabilidades de causa, acción ni certeza. La ampliación del catálogo debe basarse exclusivamente en TRAIN; no se ha validado todavía su eficacia sobre el conjunto real de logs. La procedencia de la ampliación de APT debe documentarse si el ejemplo que la motivó procede de DEV.

## Escala

| Peso | Interpretación orientativa |
|---:|---|
| 1.00 | Diagnóstico estructurado o señal de elevada utilidad |
| 0.85–0.95 | Diagnóstico específico o identificación del fallo |
| 0.70–0.80 | Señal genérica relevante o síntoma |
| 0.45–0.55 | Información complementaria |
| 0.20–0.35 | Resumen, warning o mensaje terminal |
| 0.00 | Ninguna regla diagnóstica efectiva coincide |

Estas bandas describen la intención del diseño, no una calibración empírica. El valor de cada regla es el especificado en las tablas siguientes.

## Uso en el preprocesador

Cada `Rule` contiene `id`, `family`, `weight` y `pattern` (expresión regular precompilada). Las familias agrupan herramientas y tipos de señales, no etiquetas `Cause`. Todas las reglas de `DIAGNOSTIC_PATTERNS` se compilan con `re.IGNORECASE`.

`preprocess.py` normaliza el log, añade la numeración original y llama a `line_relevance(line.partition(" ")[2])`: la búsqueda se realiza sobre cada línea normalizada sin su número, mediante `pattern.search`. Las expresiones no se evalúan sobre el bloque multilínea completo. Las barras verticales escapadas en las tablas son escapes de Markdown; el patrón Python es la fuente de verdad.

## Inventario

| Familia | Reglas |
|---|---:|
| `typescript` | 6 |
| `dependency` | 14 |
| `rust` | 7 |
| `python` | 8 |
| `cpp` | 8 |
| `cuda` | 6 |
| `build` | 9 |
| `lint` | 8 |
| `github_actions` | 7 |
| `system` | 3 |
| `network` | 3 |
| `general` | 8 |
| **Total** | **87** |

## typescript

| ID | Peso | Expresión regular |
|---|---:|---|
| `ts.compiler` | 1.00 | `\berror\s+TS\d{4,5}\s*:` |
| `ts.esbuild` | 0.90 | `\[ERROR\]\s+\S\|\bTransform failed with [1-9]\d* errors?\b` |
| `ts.vite_rollup` | 0.90 | `\b(?:RollupError\|ViteError)\s*:\|\[vite:[^\]\n]+\]\s*(?:Error\b\|Failed\b\|Could not\b)\|\bFailed to resolve import\b` |
| `ts.module` | 0.95 | `\b(?:ERR_MODULE_NOT_FOUND\|MODULE_NOT_FOUND\|ERR_REQUIRE_ESM\|ERR_PACKAGE_PATH_NOT_EXPORTED)\b\|\bCannot find (?:module\|package)\b` |
| `ts.runtime` | 0.95 | `^\s*(?:Uncaught\s+)?(?:TypeError\|ReferenceError\|SyntaxError\|RangeError\|AggregateError)\s*:\s*\S` |
| `ts.test_failure` | 0.85 | `^\s*(?:FAIL\s+\S\|[×✗]\s+\S)\|\b(?:Unhandled Rejection\|Uncaught Exception)\b` |

## dependency

| ID | Peso | Expresión regular |
|---|---:|---|
| `node.pnpm` | 0.95 | `\bERR_PNPM_[A-Z0-9_]+\b` |
| `node.npm_code` | 0.95 | `^\s*npm\s+(?:ERR!\|error)\s+(?:code\s+)?(?:ERESOLVE\|EINTEGRITY\|ENOTFOUND\|ETARGET\|E401\|E403\|E404\|EACCES\|ECONNRESET\|ETIMEDOUT\|ENOENT)\b` |
| `node.lockfile` | 1.00 | `\b(?:lockfile\|lock file\|package-lock\.json)\b.{0,160}\b(?:out of date\|outdated\|not in sync\|inconsistent\|needs? to be updated\|would have been modified)\b\|\b(?:npm ci\|frozen-lockfile)\b.{0,160}\b(?:can only install\|cannot install\|lockfile)\b` |
| `node.resolve` | 0.95 | `\b(?:unable to resolve dependency tree\|conflicting peer dependency\|No matching version found\|Could not resolve dependency)\b` |
| `node.npm_error` | 0.70 | `^\s*npm\s+(?:ERR!\|error)\s+\S` |
| `node.lifecycle` | 0.35 | `^\s*(?:ELIFECYCLE\b\|ERR_PNPM_RECURSIVE_RUN_FIRST_FAIL\b)\|\bCommand failed with exit code [1-9]\d*\b` |
| `node.yarn` | 0.85 | `^\s*(?:➤\s*)?YN(?:0001\|0009\|0018\|0028\|0035\|0041\|0060):\s*\S` |
| `apt.package_unavailable` | 0.95 | `^\s*E:\s*(?:Package .+ has no installation candidate\|Unable to locate package\|Version .+ for .+ was not found)` |
| `apt.dependencies` | 0.95 | `^\s*E:\s*(?:Unable to correct problems\|Unmet dependencies\|Held broken packages)` |
| `apt.fetch` | 0.90 | `^\s*E:\s*(?:Failed to fetch\|Unable to fetch some archives\|The repository .+ is not signed)` |
| `apt.error` | 0.70 | `^\s*E:\s+\S` |
| `apt.warning` | 0.30 | `^\s*W:\s+\S` |
| `py.pip_resolve` | 0.95 | `\b(?:ResolutionImpossible\|No matching distribution found\|Could not find a version that satisfies the requirement\|externally-managed-environment)\b` |
| `py.pip_build` | 0.80 | `\b(?:Failed building wheel\|Could not build wheels\|subprocess-exited-with-error\|Failed to build installable wheels)\b` |

## rust

| ID | Peso | Expresión regular |
|---|---:|---|
| `rust.compiler` | 1.00 | `^\s*error\[E\d{4}\]\s*:` |
| `rust.panic` | 0.95 | `\bthread\s+['\"][^'\"\n]+['\"]\s+panicked\s+at\b` |
| `rust.test_failure` | 0.85 | `^\s*test\s+\S.{0,400}\s+\.\.\.\s+FAILED\s*$\|^\s*----\s+\S.{0,300}\s+stdout\s+----\s*$` |
| `rust.test_summary` | 0.55 | `^\s*test result:\s*FAILED\b\|^\s*failures:\s*$` |
| `rust.cargo_dependency` | 0.95 | `^\s*error:\s*(?:failed to select a version\|failed to get\b\|no matching package named\|failed to load source for dependency\|failed to download\|failed to update\|failed to fetch)\b` |
| `rust.build_script` | 0.80 | `^\s*error:\s*failed to run custom build command\b` |
| `rust.cargo_terminal` | 0.35 | `^\s*error:\s*(?:could not compile\|test failed, to rerun\|aborting due to)\b` |

## python

| ID | Peso | Expresión regular |
|---|---:|---|
| `py.exception` | 0.95 | `^\s*(?:[E>]\s+)?(?:[\w]+\.)*(?:AssertionError\|AttributeError\|ImportError\|ModuleNotFoundError\|NameError\|TypeError\|ValueError\|KeyError\|IndexError\|RuntimeError\|SyntaxError\|IndentationError\|MemoryError\|OSError\|FileNotFoundError\|PermissionError\|TimeoutError\|ConnectionError\|NotImplementedError\|RecursionError\|ZeroDivisionError\|SystemError\|OverflowError\|UnicodeDecodeError\|[A-Z]\w*(?:Error\|Exception))\s*:\s*\S` |
| `py.traceback` | 0.85 | `^\s*(?:\\|\s*)?(?:Exception Group )?Traceback \(most recent call last\):` |
| `py.pytest_failure` | 0.90 | `^\s*FAILED\s+\S+::\S\|^\s*ERROR\s+\S+::\S\|\bERROR (?:at setup\|at teardown\|collecting)\b` |
| `py.pytest_assert` | 0.95 | `^\s*E\s+(?:assert\b\|AssertionError\b)\|\b(?:Arrays\|Tensors\|Scalars) are not (?:equal\|close)\b` |
| `py.unittest` | 0.85 | `^\s*(?:FAIL\|ERROR):\s+test\S*\s*\(\|^\s*FAILED\s*\((?:failures\|errors)=[1-9]\d*` |
| `py.mypy` | 1.00 | `\.pyi?:\d+(?::\d+)?:\s*error:\s*\S` |
| `py.pyright` | 0.95 | `\.pyi?:\d+:\d+\s*-\s*error:\s*\S\|\(report[A-Z]\w+\)\s*$` |
| `py.torch_assert` | 0.95 | `\b(?:INTERNAL ASSERT FAILED\|TorchRuntimeError\|BackendCompilerFailed\|DistBackendError)\b` |

## cpp

| ID | Peso | Expresión regular |
|---|---:|---|
| `cpp.compiler_location` | 1.00 | `:\d+(?::\d+)?:\s*(?:fatal\s+)?error:\s*\S` |
| `cpp.msvc` | 1.00 | `\b(?:fatal\s+)?error\s+(?:C\|LNK)\d{4}\s*:` |
| `cpp.linker_symbol` | 0.95 | `\b(?:undefined reference to\|undefined symbols? for architecture\|unresolved external symbol\|multiple definition of\|duplicate symbol\|cannot find -l\S+)\b` |
| `cpp.compiler_internal` | 0.95 | `\b(?:internal compiler error\|LLVM ERROR:\|PLEASE submit a bug report)\b` |
| `cpp.compiler_driver` | 0.85 | `^\s*(?:clang(?:\+\+)?\|gcc\|g\+\+\|cc1(?:plus)?\|collect2\|ld(?:\.lld)?\|lld-link):\s*(?:fatal\s+)?error:\s*\S` |
| `cpp.sanitizer` | 1.00 | `\b(?:ERROR:\s*(?:AddressSanitizer\|LeakSanitizer\|ThreadSanitizer\|MemorySanitizer)\|WARNING:\s*ThreadSanitizer\|UndefinedBehaviorSanitizer:\|runtime error:\s*\S)` |
| `cpp.gtest` | 0.90 | `^\s*\[\s*FAILED\s*\]\s+\S\|:\d+:\s*Failure\s*$` |
| `cpp.ctest` | 0.80 | `^\s*\d+/\d+\s+Test\s+#\d+:.*\*\*\*(?:Failed\|Exception\|Timeout\|Not Run)\|^\s*The following tests FAILED:` |

## cuda

| ID | Peso | Expresión regular |
|---|---:|---|
| `cuda.compiler` | 1.00 | `\b(?:nvcc\|ptxas\|nvlink)\s+(?:fatal\|error)\s*:\|\.cu\(\d+\):\s*error(?:\s*#\d+)?\s*:` |
| `cuda.runtime` | 1.00 | `\bCUDA (?:error\|driver error\|runtime error)\s*[:(]\|\bcudaError[A-Z]\w*\b\|\b(?:CUDA out of memory\|CUDA_ERROR_[A-Z_]+\|CUBLAS_STATUS_(?!SUCCESS\b)[A-Z_]+\|CUDNN_STATUS_(?!SUCCESS\b)[A-Z_]+\|NCCL error)\b` |
| `cuda.nccl_warning` | 0.55 | `\bNCCL WARN\b` |
| `cuda.kernel` | 0.95 | `\b(?:device-side assert triggered\|illegal memory access\|no kernel image is available\|invalid device function\|misaligned address\|too many resources requested for launch\|unspecified launch failure)\b` |
| `cuda.environment` | 0.95 | `\b(?:CUDA driver version is insufficient\|Found no NVIDIA driver\|CUDA_HOME environment variable is not set\|Failed to initialize NVML\|CUDA driver initialization failed\|NVIDIA-SMI has failed)\b` |
| `cuda.sanitizer` | 0.95 | `^\s*=========\s*(?:Invalid (?:__global__\|__shared__\|__local__)?\s*(?:read\|write)\|Race reported\|Uninitialized\|Program hit).*` |

## build

| ID | Peso | Expresión regular |
|---|---:|---|
| `build.cmake` | 0.90 | `^\s*CMake Error(?:\s+at\s+[^\n]+\|\s+in\s+[^\n]+)?\s*:` |
| `build.cmake_dependency` | 0.95 | `\b(?:Could NOT find\b\|Could not find a package configuration file\|No CMAKE_\w+_COMPILER could be found)\b` |
| `build.ninja_error` | 0.90 | `^\s*ninja:\s*error:\s*\S` |
| `build.ninja_target` | 0.55 | `^\s*FAILED:\s+\S` |
| `build.ninja_terminal` | 0.30 | `^\s*ninja:\s*build stopped:\s*subcommand failed\b` |
| `build.make` | 0.45 | `^\s*(?:g?make)(?:\[\d+\])?:\s*\*\*\*\s+\S` |
| `build.bazel` | 0.85 | `^\s*ERROR:\s+[^\n]+:\d+(?::\d+)?:\s*\S\|^\s*ERROR:\s+(?:Analysis of target\|BUILD file not found)\b` |
| `build.git` | 0.90 | `^\s*fatal:\s*(?:unable to access\|could not read\|repository .* not found\|Authentication failed\|not a git repository\|reference is not a tree\|early EOF\|the remote end hung up)\b` |
| `build.patch` | 0.85 | `\b(?:patch does not apply\|patch failed:\|CONFLICT \(content\)\|cannot apply binary patch)\b` |

## lint

| ID | Peso | Expresión regular |
|---|---:|---|
| `lint.prettier` | 0.95 | `\bCode style issues found\b\|\bRun Prettier with --write to fix\b` |
| `lint.eslint` | 0.90 | `^\s*\d+:\d+\s+error\s+\S\|\bESLint couldn.t find\b\|\bESLint:\s+\S` |
| `lint.eslint_summary` | 0.55 | `\b[1-9]\d* problems?\s*\([1-9]\d* errors?\b` |
| `lint.ruff_flake8` | 0.90 | `\.pyi?:\d+:\d+:?\s+[A-Z]{1,5}\d{2,4}\s+\S\|^\s*(?:F401\|F821\|E501\|I001\|UP\d{3}\|B\d{3}\|RUF\d{3})\s+\S` |
| `lint.clippy` | 0.95 | `^\s*(?:error\|warning):.*\bclippy::[a-z_][a-z0-9_]*\b\|^\s*=\s*(?:note\|help):.*\bclippy::[a-z_][a-z0-9_]*\b` |
| `lint.format` | 0.90 | `^\s*(?:would reformat\s+\S\|would format:\s*\S\|Diff in .+\.rs:\d+:)\|\b[1-9]\d* files? would be reformatted\b\|\bcode is not formatted\b` |
| `lint.clang_format` | 0.95 | `\bcode should be clang-formatted\b\|\[-Wclang-format-violations\]` |
| `lint.summary` | 0.55 | `^\s*Found\s+[1-9]\d*\s+errors?\b` |

## github_actions

| ID | Peso | Expresión regular |
|---|---:|---|
| `gha.runner` | 0.95 | `\b(?:runner has received a shutdown signal\|runner lost communication\|runner has lost communication\|runner is not responding\|runner was disconnected\|runner was terminated\|failed to provision (?:a )?runner)\b` |
| `gha.permissions` | 0.95 | `\b(?:Resource not accessible by integration\|Bad credentials\|Authentication failed\|Permission denied\|Access denied\|insufficient permissions\|repository not found)\b` |
| `gha.actions_config` | 0.90 | `\b(?:Unable to resolve action\|Unable to download action\|Unable to locate executable file\|Unrecognized named-value\|Unexpected value)\b` |
| `gha.quota` | 0.95 | `\b(?:API rate limit exceeded\|secondary rate limit\|artifact storage quota\|quota has been exceeded\|rate limit exceeded\|Too Many Requests)\b` |
| `gha.cancel` | 0.70 | `\b(?:The operation was canceled\|The operation was cancelled\|The job has exceeded the maximum execution time\|The action has timed out\|job was cancelled\|job was canceled)\b` |
| `gha.annotation_error` | 0.70 | `^\s*(?:##\[error\]\|::error(?:\s+[^:\n]+)?::)\s*\S` |
| `gha.annotation_warning` | 0.35 | `^\s*(?:##\[warning\]\|::warning(?:\s+[^:\n]+)?::)\s*\S` |

## system

| ID | Peso | Expresión regular |
|---|---:|---|
| `os.resources` | 0.95 | `\b(?:No space left on device\|Disk quota exceeded\|Cannot allocate memory\|Out of memory\|OOMKilled\|Too many open files\|Read-only file system)\b` |
| `os.crash` | 0.95 | `\b(?:Segmentation fault\|Illegal instruction\|Bus error\|core dumped\|SIGSEGV\|SIGABRT\|SIGILL\|SIGBUS\|SIGKILL\|SIGTERM)\b` |
| `os.command` | 0.90 | `\b(?:command not found\|No such file or directory\|Exec format error\|cannot execute binary file)\b` |

## network

| ID | Peso | Expresión regular |
|---|---:|---|
| `network.code` | 0.95 | `\b(?:ECONNRESET\|ECONNREFUSED\|ETIMEDOUT\|ENOTFOUND\|EAI_AGAIN\|ENETUNREACH\|EHOSTUNREACH\|CERT_HAS_EXPIRED\|SELF_SIGNED_CERT_IN_CHAIN)\b` |
| `network.transport` | 0.95 | `\b(?:Connection reset by peer\|Connection refused\|Could not resolve host\|Temporary failure in name resolution\|TLS handshake timeout\|certificate verify failed\|SSL certificate problem\|Network is unreachable)\b` |
| `network.http` | 0.85 | `\b(?:HTTP(?:/[\d.]+)?(?:\s+status)?\|status(?:\s+code)?\|response(?:\s+code)?)\s*[:=]?\s*(?:401\|403\|404\|408\|429\|500\|502\|503\|504)\b\|\b(?:503 Service Unavailable\|502 Bad Gateway\|504 Gateway Timeout\|429 Too Many Requests)\b` |

## general

| ID | Peso | Expresión regular |
|---|---:|---|
| `general.assertion` | 0.95 | `\b(?:AssertionError\s*:\|assertion failed\b\|assertion .{1,160} failed\b\|assertion failure\b)` |
| `general.timeout` | 0.75 | `\b(?:timed out\|timeout exceeded\|deadline exceeded\|TimeoutError\|test timeout)\b` |
| `general.retry` | 0.50 | `\b(?:retrying\|retry attempt\s+\d+\|flaky test\|intermittent failure\|rerunning failed tests)\b` |
| `general.fatal` | 0.85 | `^\s*(?:fatal(?:\s+error)?\|panic\|FATAL ERROR)\s*:\s*\S` |
| `general.error` | 0.70 | `^\s*(?:error\|\[error\]\|exception)\s*:\s*\S` |
| `general.failed` | 0.55 | `^\s*(?:FAILED\|FAILURE\|FAIL)\s*[: ]\s*\S` |
| `general.warning` | 0.30 | `^\s*(?:warning\|\[warn\]\|\[warning\])\s*[: ]\s*\S` |
| `general.exit` | 0.20 | `\b(?:Process (?:completed\|exited) with exit code\|exit status\|exit code)\s*[:=]?\s*[1-9]\d*\b` |

## Contexto (sin peso diagnóstico propio)

`CONTEXT_PATTERNS` es un catálogo disponible para futuras mejoras. **El preprocesador actual no consulta estos patrones**: no segmenta por steps, no amplía ventanas según la herramienta y no utiliza señales de recuperación para modificar los pesos. Una línea estructural puede aparecer como contexto de un ancla o en el fallback posicional, o coincidir independientemente con una regla diagnóstica.

| ID | Expresión regular | Flags explícitos |
|---|---|---|
| `gha.group_start` | `^\s*(?:##\[group\]\|::group::)` | Ninguno |
| `gha.group_end` | `^\s*(?:##\[endgroup\]\|::endgroup::)` | Ninguno |
| `gha.run` | `^\s*(?:##\[group\])?Run\s+\S` | Ninguno |
| `rust.source` | `^\s*-->\s+.+:\d+:\d+` | Ninguno |
| `python.frame` | `^\s*File "[^"]+", line \d+` | Ninguno |
| `test.expected_actual` | `^\s*(?:Expected\|Received\|Actual\|E\s+\+\|E\s+-)\s*[: ]` | `re.I` |
| `test.summary` | `\b\d+\s+(?:passed\|failed\|skipped\|xfailed\|xpassed)\b` | `re.I` |
| `recovery` | `\b(?:download completed successfully\|retry succeeded\|connection restored\|recovered successfully)\b` | `re.I` |
| `build.command` | `^\s*(?:\$\s+\|\+\s+)(?:cargo\|rustc\|pnpm\|npm\|yarn\|pytest\|python\|cmake\|ninja\|make\|nvcc\|gcc\|clang\|ruff\|mypy\|tsc\|vitest)\b` | `re.I` |

## Agregación y precedencia

Sea $l$ una línea normalizada sin numeración. Definimos las coincidencias iniciales como:

$$
M(l)=\{i:p_i.\operatorname{search}(l)\ne\varnothing\}
$$

`match_diagnostics()` construye el conjunto efectivo $I(l)$ aplicando las siguientes reglas, en este orden:

1. Si `TERMINAL_WRAPPER.fullmatch(l)` coincide, devuelve únicamente `general.exit` (0.20), sin evaluar el resto del catálogo. La expresión exige que coincida la línea completa.
2. En otro caso, evalúa todas las reglas diagnósticas. Si coincide `node.lifecycle` y aparece el código `ERR_PNPM_RECURSIVE_RUN_FIRST_FAIL` en la comprobación auxiliar (sensible a mayúsculas), elimina `node.pnpm` de las coincidencias.
3. Si queda alguna regla cuya familia no sea `general`, elimina las coincidencias de `general.error`, `general.failed`, `general.fatal` y `general.warning`. Las restantes reglas generales pueden seguir contribuyendo.

Expresión de `TERMINAL_WRAPPER` (flags `re.I`):

```regex
^\s*(?:(?:##\[error\]|::error::|error:)\s*)?(?:Process (?:completed|exited) with exit code\s+[1-9]\d*|Command failed with exit code\s+[1-9]\d*|ELIFECYCLE\s+Command failed(?: with exit code\s+[1-9]\d*)?)\.?\s*$
```

La relevancia efectiva de la línea es:

$$
r(l)=\max\left(\{w_i:i\in I(l)\}\cup\{0\}\right)
$$

La relevancia de un bloque es:

$$
R(b)=\max_{l\in b}r(l)
$$

Se utiliza el máximo, no la suma: las coincidencias múltiples y las repeticiones no incrementan directamente el valor por acumulación. `build_blocks()` calcula el score de cada línea una única vez y reutiliza estos valores para las ventanas y fusiones.

### Ejemplos sintéticos

| Línea normalizada | Reglas efectivas | Score |
|---|---|---:|
| `E: Package 'example-tool' has no installation candidate` | `apt.package_unavailable`, `apt.error` | 0.95 |
| `##[error]Process completed with exit code 100.` | `general.exit` | 0.20 |
| `ERR_PNPM_RECURSIVE_RUN_FIRST_FAIL` | `node.lifecycle` | 0.35 |
| `error: could not compile example` | `rust.cargo_terminal` | 0.35 |
| `error[E0308]: mismatched types` | `rust.compiler` | 1.00 |
| `Compiling example` | Ninguna | 0.00 |
| `W: Some index files failed to download` | `apt.warning` | 0.30 |

## Umbral de anclas

`build_blocks()` selecciona el mayor umbral disponible de `0.70`, `0.30` y `0.20` según la relevancia máxima del log. Solo reduce el umbral si no existe ninguna línea que alcance el nivel superior; las ventanas de 3 líneas anteriores y 8 posteriores pueden incluir líneas con cualquier score. Si no existen anclas, se solicita el fallback posicional (véase `PREPROCESSING.md`).

## Validación y prevención de data leakage

- Descubrir, ampliar y revisar los patrones mediante TRAIN; seleccionar pesos e hiperparámetros con TRAIN/DEV sin descubrir nuevos patrones en DEV. Congelar el catálogo antes de EVAL.
- Medir frecuencia por documento, densidad de coincidencias, distribución de scores, tasa de fallback, tokens retenidos, latencia y memoria. Las métricas de recuperación de evidencias quedan pendientes del etiquetado manual.
- Evaluar las coincidencias falsas, las anclas ausentes y la aportación de cada regla mediante estudios de ablación. Una coincidencia de red, CUDA o timeout no establece por sí sola una causa `infra` o `flaky`.
- La compilación de las 87 expresiones y los ejemplos sintéticos anteriores se comprobaron contra el módulo adjunto; no son una evaluación del dataset ni una validación de los pesos.
