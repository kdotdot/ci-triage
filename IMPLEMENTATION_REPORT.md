# Informe de implementación

## Resultado

Se ha implementado el sistema declarativo de pipelines, integrado con CLI, HTTP,
evaluación y exportación GGUF. `positive-rules` es el predeterminado. Los nuevos
TOML solo aceptan componentes registrados. El cliente TypeScript no se ha modificado.

La API pública es:

```python
from ci_triage.configuration import (
    ComponentConfig,
    PipelineConfig,
    build_pipeline,
    list_pipeline_configs,
    load_pipeline,
    load_pipeline_config,
)
```

La estructura y las firmas se validan sin modelos ni imports de backends pesados.
La factoría comprueba los recursos locales antes de construir componentes y
reutiliza el cálculo existente del presupuesto del prompt. No se han cambiado
algoritmos de compresión, diagnóstico, prompts, política ni umbrales de seguridad.

## Archivos creados

```text
src/ci_triage/configuration/__init__.py
src/ci_triage/configuration/schemas.py
src/ci_triage/configuration/loader.py
src/ci_triage/configuration/registry.py
src/ci_triage/configuration/factory.py
src/ci_triage/configs/pipelines/identity-rules.toml
src/ci_triage/configs/pipelines/head-tail-rules.toml
src/ci_triage/configs/pipelines/positive-rules.toml
src/ci_triage/configs/pipelines/qwen3-base.toml
src/ci_triage/configs/pipelines/qwen3-tuned.toml
src/ci_triage/runtime.py
evaluation/configs/production.toml
tests/unit/configuration/conftest.py
tests/unit/configuration/test_schemas.py
tests/unit/configuration/test_loader.py
tests/unit/configuration/test_registry.py
tests/unit/configuration/test_factory.py
tests/unit/configuration/test_services.py
tests/unit/configuration/test_evaluation.py
docs/configuration.md
DECISIONS_AI_GEN.md
IMPLEMENTATION_REPORT.md
```

## Archivos modificados

```text
.env.example
Makefile
pyproject.toml
src/ci_triage/__init__.py
src/ci_triage/cli.py
src/ci_triage/api.py
evaluation/config.py
evaluation/runner.py
evaluation/configs/rules.toml
training/export_gguf.py
tests/unit/test_diagnosis_evaluation.py
tests/unit/test_lora_workflow.py
README.md
evaluation/README.md
training/README.md
```

El árbol ya tenía cambios en `src/ci_triage/configs/assets.toml` y
`training/export_gguf.py`. Se ha conservado el manifiesto sin editarlo y se ha
trabajado sobre la versión existente del exportador, preservando la normalización
de ambos modelos, fusión LoRA, verificaciones de tensores y gestión de intermedios.
`DECISIONS.md` permanece intacto; su actualización explicativa está en la copia
solicitada `DECISIONS_AI_GEN.md`.

## Decisiones y compatibilidad

- CLI y HTTP estaban vacíos. Se han implementado como adaptadores mínimos; no
  existía un pipeline predeterminado ni códigos de salida operativos que conservar.
  CLI recibe JSON completo por archivo/stdin. Código 2 indica entrada o
  inicialización inválida; una ejecución válida produce JSON y código 0.
- HTTP utiliza la biblioteca estándar, sin FastAPI ni dependencias nuevas. Expone
  `POST /v1/triage`, construye antes de escuchar y serializa todo el pipeline con
  un lock. `CI_TRIAGE_PIPELINE` selecciona la definición; `--pipeline` tiene prioridad.
- Los fallos de ejecución en CLI/HTTP producen `unknown/escalate`; los de
  inicialización son explícitos. El núcleo sigue propagando errores y evaluación
  los contabiliza como fallos, preservando la interpretación de las métricas.
- Los modelos relativos se resuelven desde `MODELS_DIR`. Las referencias a TOML
  en experimentos se resuelven desde el archivo de experimento. Los nombres
  incorporados se resuelven con `importlib.resources`.
- Los parámetros efectivos incluyen defaults obtenidos de los constructores.
  El chequeo exacto del presupuesto requiere el vocabulario del backend y se
  realiza durante inicialización; las relaciones numéricas se comprueban antes.
- La evaluación conserva catálogos y composición experimental, incluidos controles
  de bytes y `EscalatePolicy`. Los pipelines de producción usan exclusivamente la
  nueva factoría. Los backends se cierran entre experimentos y al cerrar el servicio.
- `rules.toml` usa ahora el tokenizador GGUF base y tres pipelines de producción:
  pasa de 14 a 15 experimentos. `smoke.toml` conserva sus 14 experimentos. Se
  documenta la diferencia frente al tokenizador HF de resultados históricos.
- El split permanece en `--split`; no se añade otro campo al TOML de evaluación.
  La suite `production.toml` requiere `--stage end_to_end`.
- El exportador genera dos TOML de pipeline y los referencia desde
  `comparison.toml`, que conserva también sus catálogos para etapas aisladas.
  Los GGUF referenciados son los de esa exportación, no los assets congelados.
  `--compressor` acepta IDs y antiguas referencias de clases registradas; rechaza
  cualquier otra antes de cargar pesos. Las rutas de pesos exportadas son absolutas.
- Se conserva `uv_build`: incluye los TOML automáticamente. No se ha añadido una
  regla de empaquetado innecesaria ni modificado dependencias o lockfile.
- `make test` usa `python -m pytest` para que se encuentre `evaluation` desde el
  checkout. Los dos tests previos del exportador simulaban `merge_adapter`, que ya
  no existía en la versión de partida; ahora simulan el flujo real sin cargar pesos.
- Se elimina el `del tokenizer` de una variable capturada por una función local
  del exportador, que provocaba F821 en Ruff. Su vida sigue limitada a esa función;
  no cambia la exportación ni la liberación de los modelos.

## Comandos de uso

Con modelos previamente adquiridos y verificados:

```bash
uv sync --extra inference
uv run ci-triage --list-pipelines
uv run ci-triage request.json --pipeline positive-rules
uv run ci-triage --pipeline ./custom.toml < request.json
CI_TRIAGE_PIPELINE=qwen3-tuned uv run ci-triage-server
make eval EVAL_CONFIG=evaluation/configs/production.toml EVAL_STAGE=end_to_end \
  EVAL_OUTPUT=evaluation/results/production_train_v1
```

El ejemplo completo de TOML y las reglas de rutas, assets, presupuestos y registro
de componentes están en [docs/configuration.md](docs/configuration.md).

## Verificación realizada

| Comprobación | Resultado observado |
|---|---|
| Base: `uv run --no-sync python -m pytest -q` | 105 correctos, 2 fallos previos del exportador |
| Final: `uv run --no-sync python -m pytest -q` | **177 correctos**, 3,27 s |
| Ruff check de todos los archivos Python afectados | Correcto |
| Ruff format check de Python afectado y documentación | Correcto, 26 archivos |
| `uv run --no-sync ruff check . --statistics` | 209 incidencias previas fuera de los archivos afectados; había 210 al empezar |
| Ruff format global | Permanece el formato previo de `tests/unit/test_rule_based_diagnoser.py` |
| `npm --prefix client test` | 1 test correcto |
| `npm --prefix client run typecheck` | Correcto; no se ha modificado TypeScript |
| `uv build --offline --out-dir /tmp/ci-triage-build-final` | Wheel y sdist generados localmente |
| Instalación de wheel en `/tmp`, importación fuera del checkout | Correcta; cinco pipelines cargables sin modelos |
| Recursos del wheel | `assets.toml` y los cinco TOML de pipelines presentes |
| `git diff --check` | Correcto |

La suite incluye tests HTTP reales sobre un puerto efímero de loopback, con
backend simulado, y tests de concurrencia, reutilización, fallback y cierre.
Los tests de evaluación usan muestras sintéticas y comprueban procedencia,
hashes de archivos ficticios y liberación secuencial. Los tests de exportación
simulan conversión y verifican ambos modos de conservación de intermedios.

No se ha ejecutado inferencia con los pesos reales, entrenamiento, descarga de
assets, evaluación masiva ni selección de parámetros sobre EVAL. Los tiempos de
tests no representan latencia de inferencia. No hay un comprobador estático Python
configurado; se ha ejecutado el typecheck TypeScript existente.

## Limitaciones pendientes

- Los modelos aún no están publicados y el manifiesto mantiene `...` para URL y
  SHA-256. La descarga/verificación de modelos sigue fuera del alcance indicado.
  `make setup` aún depende de esos scripts pendientes.
- No se ha medido p95 ni RAM en hardware objetivo. No hay cancelación forzosa del
  backend al alcanzar 10 s; el cliente debe mantener su timeout y fallback.
- El servidor HTTP es una implementación local de PoC; no se añaden administración,
  múltiples workers ni recarga dinámica.
- Se preservan las limitaciones de diagnóstico y decisión existentes: confianza
  constante del LLM y ausencia de un catálogo ejecutable de local-fix.
- El cliente TypeScript sigue siendo el esqueleto original, fuera de esta tarea.
- El lint global no queda limpio por incidencias existentes en archivos ajenos;
  no se ha reformateado ni refactorizado ese código.

No se han creado commits, publicado releases, subido archivos ni modificado
anotaciones, splits, pesos o hashes del manifiesto.
