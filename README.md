# ci-triage

Diagnóstico local de fallos de CI. Recibe una petición JSON con el log y el
historial de intentos, clasifica la causa y propone una acción con evidencias
extraídas del log original. Ofrece CLI, servicio HTTP y evaluación reproducible.

Los pipelines se configuran con TOML. `positive-rules` es el predeterminado;
las variantes Qwen3 usan modelos GGUF locales de 0.6B y 1.7B, base o ajustados.
La inferencia local no envía logs a servicios externos.

## Instalación

Necesitas Git, Make, uv, Node.js y npm. Python se gestiona con uv; el proyecto
requiere Python 3.12 o posterior y fija su versión en `.python-version`.
La instalación de `llama-cpp-python` puede requerir CMake y un compilador C/C++.

```bash
git clone https://github.com/kdotdot/ci-triage.git
cd ci-triage
make setup
```

`make setup` instala las dependencias, descarga el dataset y los modelos definidos
en [assets.toml](src/ci_triage/configs/assets.toml) y verifica sus hashes.
Para instalar solo las dependencias, usa `make deps`.

Por defecto, los recursos se guardan en `~/.local/share/ci-triage/datasets` y
`~/.local/share/ci-triage/models`. Puedes cambiar esas rutas con `DATASETS_DIR` y
`MODELS_DIR` antes de instalar o ejecutar; también se respeta `XDG_DATA_HOME`.
Los pipelines de reglas necesitan el vocabulario del GGUF base.

## Comandos principales

Ejecuta los comandos desde la raíz del repositorio. `make` muestra la ayuda.

| Comando | Función |
| --- | --- |
| `make setup` | Instala dependencias, descarga y verifica recursos. |
| `make serve` | Arranca el servicio HTTP en `127.0.0.1:8000`. |
| `make eval` | Evalúa los pipelines locales sobre EVAL e imprime una tabla Markdown. |
| `make test` | Ejecuta tests Python, incluidos los de integración, y del cliente TypeScript. |
| `make check` | Comprueba formato, lint de Python y tipos de TypeScript sin modificar archivos. |

## Uso

Guarda una petición como `request.json`:

```json
{
  "repo": "owner/repo",
  "ciProvider": "github-actions",
  "headSha": "abc123",
  "jobName": "typecheck",
  "log": "setup\nerror TS2322: incompatible types\n",
  "previousAttempts": []
}
```

`previousAttempts` es obligatorio. Un array vacío indica que no hubo intentos
previos de triage; envía el historial real para evitar reintentos repetidos del
mismo commit. La entrada es el contrato JSON completo, no un log de texto aislado.

```bash
# CLI: archivo o stdin; resultado JSON en stdout
uv run --no-sync ci-triage request.json
uv run --no-sync ci-triage < request.json

# Consultar los pipelines disponibles
uv run --no-sync ci-triage --list-pipelines

# HTTP: iniciar el servidor y enviar la petición desde otra terminal
make serve
curl -sS http://127.0.0.1:8000/v1/triage \
  -H 'Content-Type: application/json' --data-binary @request.json
```

Para usar otro pipeline:

```bash
uv run --no-sync ci-triage request.json --pipeline qwen3-tuned-1-7
make serve CONFIG=qwen3-tuned-1-7
```

El catálogo incluye `identity-rules`, `head-tail-rules`, `positive-rules`,
`qwen3-base-0-6`, `qwen3-tuned-0-6`, `qwen3-base-1-7` y `qwen3-tuned-1-7`.
También puedes pasar una ruta TOML. Las definiciones están en
[src/ci_triage/configs/pipelines](src/ci_triage/configs/pipelines).

### Probar una muestra con el cliente TypeScript

Con el dataset instalado y Node.js con soporte nativo de TypeScript (probado en v26), inicia el servidor con
`make serve`. En otra terminal, desde la raíz del proyecto, ejecuta uno de estos ejemplos.

```bash
npm --prefix client start -- --split eval --sample_n 1
npm --prefix client start -- --split train --sample_n 2 --open
```

`--sample_n` empieza en 1 y sigue el orden de las filas no vacías del manifiesto
de `train` o `eval`. El cliente simula el primer triage (`previousAttempts: []`)
y envía solo la petición a `http://127.0.0.1:8000/v1/triage`.
La consola muestra cuatro secciones en orden: `TriageRequest` (con el log
completo), el log comprimido con sus números de línea originales, `TriageResult`
y `annotation`. El cliente solicita `Accept: application/x-ndjson` para mostrar
la compresión antes de que termine el diagnóstico. Sin esa cabecera, el servidor
sigue devolviendo únicamente el JSON de `TriageResult`. `--open` abre el log original
en el editor de texto predeterminado del sistema.

Si el servidor falla, la respuesta es inválida o se agotan los 10 segundos,
el cliente devuelve `escalate` con `model.name = "client-fallback"` y termina
con código 1. Comprueba que `make serve` esté en ejecución.

## Evaluación

`make eval` usa [production.toml](evaluation/configs/production.toml), el split
`eval` y `--no-frontier`. Guarda los resultados en
`evaluation/results/production_eval` e imprime la tabla Markdown si termina sin
errores. Por defecto asume que las muestras no tienen intentos previos de triage.

```bash
# Desarrollo sobre TRAIN
make eval-dev EVAL_OUTPUT=evaluation/results/dev_v1

# Evaluación final sobre EVAL
make eval EVAL_OUTPUT=evaluation/results/final_v1

# Reanudar la misma ejecución, con datos y configuración compatibles
make eval EVAL_OUTPUT=evaluation/results/final_v1 EVAL_ARGS='--resume'
```

Usa un directorio nuevo en cada ejecución, salvo al reanudar una que ya tenga
`run.json`. `EVAL_OUTPUT` cambia el destino, no el split. Puedes ajustar
`EVAL_CONFIG`, `EVAL_SPLIT`, `EVAL_HISTORY` y `EVAL_ARGS`.

### Referencias frontera

`evaluation/references/` contiene respuestas guardadas del modelo frontera;
`evaluation/results/` contiene predicciones, métricas e informes de evaluación.
Para comparar con una referencia existente, completa y compatible:

```bash
make eval-with-frontier-reference \
  EVAL_OUTPUT=evaluation/results/combined_v1 \
  EVAL_ARGS='--frontier-dir evaluation/references/flash-lite'
```

Este comando reutiliza respuestas sin llamar a la API. Sin `--frontier-dir`,
busca referencias del split en el directorio configurado.

`make eval-frontier` prepara las entradas sin enviarlas. Añadir
`EVAL_ARGS='--send'` genera referencias mediante la API externa: requiere
`OPENROUTER_API_KEY`, envía los logs y consume créditos. Consulta la
[guía de evaluación](evaluation/README.md) para configurar el modelo y las muestras.

### Tabla Markdown

Genera una tabla de resultados existentes, sin repetir inferencia:

```bash
make eval-table EVAL_OUTPUT=evaluation/results/final_v1 > tabla.md

# Combinar varias ejecuciones
make eval-table \
  TABLE_RUNS="evaluation/results/flash-lite evaluation/results/final_v1" \
  > comparacion.md
```

La tabla incluye diagnóstico, decisión, compresión, evidencia, RSS, p95 y coste
por 100 llamadas válidas; los errores aparecen separados. El coste supone que
`local-fix` funciona cuando la referencia es `lint` con acción `local-fix`.
Cada fila conserva las muestras de su ejecución: combinar resultados no las empareja.

## Desarrollo

```bash
make deps
make test
make check
```

Los tests usan datos temporales y un backend simulado; no necesitan modelos
reales, GPU ni acceso a APIs. Los de HTTP abren sockets locales.
Puedes ejecutar `make test-unit`, `make test-integration` o `make test-client`
por separado. `make test-coverage` mide la cobertura de `ci_triage` con los tests unitarios.

`make format` aplica el formato de Python y `make lint-fix` corrige los problemas
que Ruff puede resolver automáticamente. `make build-client` compila el cliente.
Para instalar las dependencias de entrenamiento, usa
`uv sync --locked --group training`; consulta [entrenamiento y exportación](training/README.md).

## Estructura y documentación

| Ruta | Contenido |
| --- | --- |
| `src/ci_triage/` | Contratos, pipelines, compresión, diagnóstico, política, CLI y HTTP. |
| `evaluation/` | Evaluación, referencias, informes y notebooks. |
| `training/` | Entrenamiento LoRA y exportación GGUF. |
| `data/` | Adquisición y documentación del dataset. |
| `scripts/` | Descarga y verificación de recursos. |
| `tests/` | Tests unitarios y de integración de Python. |
| `client/` | Cliente TypeScript para probar muestras del dataset por HTTP. |

Consulta el [enunciado](ENUNCIADO.md), las [decisiones](DECISIONS.md),
la [ficha del dataset](data/DATASHEET.md) y el
[notebook de resultados](evaluation/notebooks/overview.ipynb).

## Limitaciones

El timeout de 10 segundos del cliente TypeScript limita la espera del cliente.
El servidor Python puede continuar la inferencia tras la desconexión.
Los tests no acreditan por sí solos la latencia, la memoria ni el límite
del 3 % de reintentos sobre fallos reales: esas condiciones se comprueban con
resultados de evaluación sobre los modelos y hardware utilizados.
