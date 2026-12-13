# ci-triage

Diagnóstico local de fallos de CI mediante pipelines declarativos. CLI, HTTP y
evaluación construyen los mismos componentes desde TOML. El pipeline por defecto
es **`positive-rules`**; `qwen3-base` y `qwen3-tuned` usan inferencia local GGUF.

## Dependencias necesarias

- **Base para trabajar con el repositorio completo:** Git, Make, uv, Node.js y npm.
  uv gestiona Python y las dependencias Python; Node.js y npm se usan para el cliente TypeScript.
- **Generación del dataset:** GitHub CLI (`gh`), autenticado con `gh auth login`,
  y la variable `GITHUB_TOKEN` para descargar los logs de GitHub Actions.
  El etiquetado con el modelo profesor requiere además `OPENROUTER_API_KEY`.
- **Entrenamiento y exportación:** las dependencias del grupo `training`, una GPU
  NVIDIA compatible con CUDA y BF16, y un checkout de `llama.cpp` con las dependencias
  de `convert_hf_to_gguf.py` y el ejecutable `llama-quantize` compilado. Para compilarlo
  hacen falta CMake y un compilador C/C++.

## Setup
```bash
git clone https://github.com/kdotdot/ci-triage.git
make setup # Descargar y verificar datos y modelos
```

## Comandos con Make

Ejecuta estos comandos desde la raíz del repositorio. `make` o `make help`
muestra los cinco comandos principales:

| Comando | Descripción |
| --- | --- |
| `make setup` | Instala las dependencias Python y del cliente, descarga el dataset y los modelos, y verifica los recursos. |
| `make eval` | Evalúa los pipelines locales sobre el split **EVAL**, sin referencias frontera, e imprime una tabla Markdown al terminar correctamente. |
| `make test` | Ejecuta todos los tests Python, incluidos los de integración, y los tests del cliente TypeScript. |
| `make serve` | Arranca el servicio HTTP con el pipeline `positive-rules` por defecto. |
| `make check` | Comprueba formato y lint de Python y tipos de TypeScript, sin corregir archivos. |

Para seleccionar otro pipeline al arrancar el servicio:

```bash
make serve CONFIG=qwen3-tuned-1-7
```

### Evaluación local y con referencias

`make eval` usa `--no-frontier`. Por defecto lee
`evaluation/configs/production.toml`, evalúa el split `eval` y guarda los resultados
en `evaluation/results/production_eval`. `make eval-dev` evalúa sobre `train`.
El historial predeterminado es `--assume-first-triage`: supone que no hubo intentos
previos de triage.

```bash
# Evaluación local final, con un directorio de salida nuevo
make eval EVAL_OUTPUT=evaluation/results/production_eval_v2

# Evaluación local de desarrollo
make eval-dev EVAL_OUTPUT=evaluation/results/production_train_v2

# Reanudar una ejecución compatible que ya tenga run.json
make eval EVAL_OUTPUT=evaluation/results/production_eval_v2 EVAL_ARGS='--resume'

# Evaluación local junto con referencias frontera ya guardadas
make eval-with-frontier-reference \
  EVAL_OUTPUT=evaluation/results/combined_eval_v2 \
  EVAL_ARGS='--frontier-dir evaluation/references/flash-lite'
```

`eval-with-frontier-reference` permite incorporar las referencias guardadas;
sin `--frontier-dir`, busca las del split en el directorio configurado. No llama
a una API externa. Las referencias deben estar completas y corresponder a las
mismas peticiones. Ambos comandos de evaluación imprimen la tabla Markdown
cuando la evaluación termina sin errores.

Puedes ajustar `EVAL_CONFIG`, `EVAL_SPLIT`, `EVAL_OUTPUT`, `EVAL_HISTORY` y
`EVAL_ARGS`. Cambiar `EVAL_OUTPUT` solo cambia el destino: para seleccionar TRAIN
usa `EVAL_SPLIT=train` o `make eval-dev`. Usa un directorio nuevo para cada
evaluación, salvo que estés reanudando una ejecución compatible con `--resume`.

`make eval-frontier` prepara las entradas del modelo frontera sin enviarlas.
Para generar referencias mediante la API se usa `EVAL_ARGS='--send'`, que requiere
`OPENROUTER_API_KEY` y consume créditos. Consulta la
[guía de evaluación frontera](evaluation/README.md#comparar-los-tres-compresores-con-un-modelo-frontera).

### Tablas Markdown de resultados guardados

`make eval-table` genera la tabla sin ejecutar inferencia ni modificar resultados.
Por defecto lee `EVAL_OUTPUT`; `TABLE_RUNS` permite combinar varios directorios:

```bash
make eval-table EVAL_OUTPUT=evaluation/results/production_eval > tabla.md

make eval-table \
  TABLE_RUNS="evaluation/results/flash-lite evaluation/results/production_eval" \
  > comparacion.md
```

La tabla incluye diagnóstico, decisión, compresión, evidencia, memoria, latencia
y coste por 100 llamadas válidas. Para el coste, `local-fix` se considera exitoso
cuando la referencia es `lint` con acción `local-fix`. Al combinar resultados,
cada experimento conserva las muestras de su ejecución.

### Comprobaciones y mantenimiento

También están disponibles `make test-unit`, `make test-integration` y
`make test-client` para ejecutar cada grupo por separado. `make test-coverage`
mide la cobertura de `ci_triage` con los tests unitarios y genera un informe HTML.

`make format` aplica el formato de Python y `make lint-fix` aplica las correcciones
automáticas de Ruff. Para comprobarlos por separado sin cambios, usa
`make format-check` y `make lint`. `make check-client` comprueba los tipos y
`make build-client` compila el cliente TypeScript.

## Comandos
```bash
# Consultar ayuda
uv run ci-triage --help
uv run ci-triage-server --help

# Listar pipelines
uv run ci-triage --list-pipelines

# Diagnosticar una petición JSON
uv run ci-triage request.json --pipeline positive-rules

# Leer la petición desde stdin
uv run ci-triage < request.json

# Arrancar el servidor
uv run ci-triage-server --host 127.0.0.1 --port 8000
```

## Instalacion



Configura las credenciales antes de generar y etiquetar el dataset:

```bash
export GITHUB_TOKEN="$(gh auth token)"
export OPENROUTER_API_KEY="tu-clave-de-openrouter"
```

### Descargar e instalar UV

#### Linux y macOS:
```
curl -LsSf https://astral.sh/uv/install.sh | sh
```
#### Windows:
```
irm https://astral.sh/uv/install.ps1 | iex
```

### Resolucion de dependencias Python

Instalar la version de Python especificada en .python-version
```
uv python install
```

## Ejecutar

Con los modelos ya adquiridos y verificados en
`$MODELS_DIR/models-v1.0.0/{base,tuned}-Q4_K_M.gguf`:

```bash
uv sync --extra inference
uv run ci-triage --list-pipelines
uv run ci-triage request.json --pipeline positive-rules
```

También se acepta un `TriageRequest` JSON completo por stdin:

```bash
uv run ci-triage < request.json
CI_TRIAGE_PIPELINE=qwen3-tuned uv run ci-triage-server
```

El servidor escucha en `127.0.0.1:8000` y recibe `POST /v1/triage` con
`Content-Type: application/json`. `--pipeline` permite seleccionar otro nombre o
una ruta TOML; en HTTP tiene prioridad sobre `CI_TRIAGE_PIPELINE`. `make serve`
utiliza `CONFIG=positive-rules` por defecto; se puede cambiar `CONFIG`.

Ejemplo de `request.json`:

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

El array vacío significa historial conocido sin intentos previos. No se inventan
metadatos para logs de texto aislados. La salida CLI es JSON con campos del contrato,
incluido `latencyMs`; los errores van a stderr. Código 2 indica entrada o
inicialización inválida. Un fallo durante el diagnóstico devuelve `escalate`.

**Recursos:** incluso los pipelines de reglas usan el vocabulario del GGUF base.
Enumerar y validar TOML no requiere modelos ni `llama-cpp-python`. Las releases de
modelos y sus scripts de descarga/verificación aún están pendientes; los `...` del
manifiesto no son hashes verificados. No hay descargas automáticas al cargar pipelines.
Los smoke tests funcionan sin modelos, GPU, Internet ni dataset completo.

Consulta [configuración y recursos](docs/configuration.md),
[evaluación](evaluation/README.md), [entrenamiento/exportación](training/README.md)
y [decisiones actualizadas](DECISIONS_AI_GEN.md).

## Comprobaciones

```bash
uv run --no-sync python -m pytest -q
uv run --no-sync ruff check .
uv run --no-sync ruff format --check .
```

El cliente TypeScript queda fuera del alcance de esta implementación. No se han
medido memoria ni p95 de inferencia real; tampoco hay cancelación forzosa del backend
al llegar a 10 s. El consumidor debe mantener su timeout y fallback.

# Organización del repositorio

`src/ci_triage`:  Núcleo del servicio. Código necesario en producción
`data`:  Adquisición, curación y documentación del dataset
`client`:  Cliente TypeScript minimo
`evaluation`:  Metodología experimental
`training`:  Ajuste del modelo local
`src/ci_triage/configs/pipelines`:  Pipelines de producción
`evaluation/configs`:  Configuraciones experimentales
`scripts`:  Instalación y distribución
`tests`:  Tests Python
`artifacts`:  Archivos descargados o generados; gitignored

## Dependencias Python y entrenamiento

El proyecto utiliza **uv**. Las dependencias se declaran en `pyproject.toml` y
se resuelven en `uv.lock`. Ejecuta estos comandos desde la raíz del repositorio.

Para crear el grupo `training` dentro de `[dependency-groups]` e instalarlo junto
al extra de inferencia:

```bash
uv add --group training --no-sync torch peft accelerate safetensors
uv sync --group training --extra inference
```

El primer comando actualiza `pyproject.toml` y `uv.lock`; solo es necesario para
dar de alta el grupo. `transformers` ya pertenece a las dependencias principales
y `llama-cpp-python` al extra `inference`.

Para entrenar durante tres épocas y exportar los modelos base y ajustado a GGUF
con la misma cuantización:

```bash
uv run --group training --extra inference python training/train-lora.py \
  --dataset-dir /ruta/failed_gh_ci \
  --llama-cpp-dir /ruta/llama.cpp \
  --output-dir artifacts/lora-poc-v1 \
  --n-ctx 4096 --max-tokens 192 --compression-tokens 4096 \
  --quantization Q4_K_M --n-threads 8
```

Sustituye las rutas por las locales. Necesitas los modelos HF/GGUF, una GPU CUDA
con BF16 y las herramientas de conversión de llama.cpp. Consulta
[training/README.md](training/README.md) para preparar el entorno, auditar los
datos sin entrenar, exportar un adaptador existente y evaluar ambos modelos.

## Adquisición de datos

Install (DATA ACQUIRE):

Install python dependencies:

```bash
uv sync
```

Install gh:
macos: brew install gh
ubuntu: sudo apt-get install gh
fedora: sudo dnf install gh

``` gh auth login --hostname github.com --web ```

Update .zshrc / .bashrc:
``` export GITHUB_TOKEN="$(gh auth token)"  ```

Install uv:
sudo dnf install uv

Install node26 y npm:
sudo dnf install -y nodejs26 nodejs26-bin nodejs26-npm nodejs26-npm-bin

Install rust & rtk:

curl -fsSL https://raw.githubusercontent.com/rtk-ai/rtk/refs/heads/master/install.sh | sh

export DATASETS_DIR="~/Datasets"
export MODELS_DIR="~/models"
export GITHUB_TOKEN="$(gh auth token)"

## Entrenamiento
Compilar llama.cpp para cuantizar modelos
```
git clone https://github.com/ggml-org/llama.cpp.git "$HOME/llama.cpp"

cd "$HOME/llama.cpp"

cmake -B build -DCMAKE_BUILD_TYPE=Release -DGGML_CUDA=OFF

cmake --build build --target llama-quantize -j "$(nproc)"
```

### Evaluación de producción

`make eval EVAL_OUTPUT=evaluation/results/production_train_v1` compara reglas,
Qwen base y Qwen ajustado con progreso, compresión, coste, p95 y memoria.
Usa `EVAL_ARGS='--resume'` con el mismo directorio para continuar una ejecución.
`uv run --no-sync python -m evaluation.report evaluation/results/production_train_v1`
regenera los informes sin inferencia. Consulta [evaluación](evaluation/README.md)
para seleccionar muestras y entender las métricas.

`make eval-frontier EVAL_SPLIT=eval EVAL_ARGS='--dry-run'` prepara las entradas
de Identity, Head/Tail y Positive Rules sin red. La [guía de evaluación frontera](evaluation/README.md#comparar-los-tres-compresores-con-un-modelo-frontera)
explica cómo generar referencias con `--send` y puntuarlas después con `make eval`.
