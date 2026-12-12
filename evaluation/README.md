# Evaluación modular

Los cuatro evaluadores usan el mismo `Dataloader`, configuración TOML, selección de
muestras, métricas y formato de resultados. Se ejecutan desde la raíz del repositorio.

| Etapa | Unidad evaluada | Métricas principales |
| --- | --- | --- |
| `compression` | Cada compresor | Tokens, reducción, presupuesto, líneas, evidencia conservada, latencia |
| `diagnosis` | Compresor × diagnosticador | Compresión + accuracy, macro-F1, cobertura, confusión y evidencia |
| `decision` | Compresor × diagnosticador × política | Diagnóstico + acciones, reintentos sobre fallos reales, historial y coste |
| `end_to_end` | Cada pipeline declarado | Resultado real de `pipeline.run(request)`, calidad, decisión y latencia completa de esa llamada |

`diagnosis` y `decision` recorren el producto cartesiano de los componentes declarados.
Los pipelines de producción se referencian por nombre o ruta TOML. El formato anterior
se conserva para composición experimental y smoke tests con componentes de control. No se reconstruye su comportamiento en el evaluador.

## Ejecutar

Instala las dependencias con `uv sync --locked`. `rules.toml` usa el tokenizador local
Qwen3-1.7B, los compresores identity, head-tail y positive-rules, el diagnosticador de
reglas, dos políticas y tres pipelines de producción. Son **15 experimentos**. El tokenizador debe
estar instalado en `MODELS_DIR/models-v1.0.0/base-Q4_K_M.gguf`; se aplica el directorio por defecto de
`ci_triage.paths` cuando la variable no está definida.

```bash
uv run --no-sync python -m evaluation.runner \
  --config evaluation/configs/rules.toml \
  --split train --assume-first-triage \
  --output evaluation/results/rules_train_v1
```

`--dataset-dir /ruta/failed_gh_ci` permite elegir otra copia del dataset; por defecto se
usa `DATASETS_DIR/failed_gh_ci`. Para aislar una etapa, añade `--stage compression`,
`diagnosis`, `decision` o `end_to_end`. También hay entradas independientes:

```bash
uv run --no-sync python -m evaluation.diagnosis \
  --config evaluation/configs/rules.toml \
  --split train --assume-first-triage \
  --output evaluation/results/diagnosis_train_v1
```

Sustituye `evaluation.diagnosis` por `evaluation.compression`, `evaluation.decision`
o `evaluation.end_to_end` para las demás etapas. El nombre del archivo es
`end_to_end.py`, para poder usarlo como módulo Python.

```bash
make eval EVAL_CONFIG=evaluation/configs/rules.toml \
  EVAL_STAGE=all EVAL_SPLIT=train EVAL_OUTPUT=evaluation/results/rules_train_v2
```

`make eval` usa TRAIN por defecto. `EVAL_ARGS` permite añadir argumentos como
`--dataset-dir`; `EVAL_HISTORY` permite sustituir `--assume-first-triage`.
La configuración `smoke.toml` ejecuta la misma matriz sin pesos descargados, con un
contador de bytes UTF-8. Sirve para comprobar la infraestructura; sus «tokens» no son
comparables con los de un modelo de lenguaje.

### Datos e historial

- Elige explícitamente `--split train` o `--split eval`. Desarrolla y selecciona
  configuraciones en TRAIN; reserva EVAL para la evaluación final.
- `--sample-ids seleccion.json` acepta un array JSON de IDs únicos dentro del split.
  El orden sigue siendo el del manifiesto congelado. Los IDs ausentes provocan error.
- `--experiment diagnosis/identity--rules` filtra un experimento; se puede repetir.
- Debes indicar `--assume-first-triage` (historial vacío **sintético**) o
  `--history history.json`. Este último es un objeto `sampleId -> previousAttempts`
  con historial de triage fiable y una entrada para cada muestra cargada del split.
  No se infiere historial de triage a partir de reintentos retrospectivos del dataset.
- Los archivos históricos de `splits/diagnosis/` no se consumen automáticamente.
  Para reutilizar sus selecciones, exporta sus IDs a un array JSON y selecciona TRAIN.
- Los componentes reciben solo entradas de inferencia. Las anotaciones se usan
  después, para puntuar, y se separan resultados revisados por humanos y no revisados.

## Pipelines de producción

```toml
seed = 42
pipelines = ["positive-rules", "qwen3-base", "qwen3-tuned", "./custom-pipeline.toml"]
```

El split continúa seleccionándose con `--split`, no dentro del TOML. Las rutas de
pipeline son relativas al archivo de experimento. Dentro de cada pipeline,
`model_name` relativo se interpreta desde `MODELS_DIR`, igual que en CLI y HTTP.

```bash
make eval EVAL_CONFIG=evaluation/configs/production.toml EVAL_STAGE=end_to_end \
  EVAL_OUTPUT=evaluation/results/production_train_v1
```

Esta suite solo contiene pipelines completos: selecciona `end_to_end`. `rules.toml`
conserva las cuatro etapas y usa el GGUF base también en las etapas aisladas;
`smoke.toml` conserva sus 14 experimentos con conteo de bytes, sin modelos reales.
El cambio de tokenizador HF a GGUF en `rules.toml` y los metadatos de modelo de las
nuevas definiciones se registran explícitamente; no se presupone que los resultados
históricos sean idénticos.

Los pipelines de producción pasan exclusivamente por `load_pipeline_config()` y
`build_pipeline()`. Se construyen y liberan uno por uno, incluso si falla un
experimento. `run.json.reproducibility.pipelines` conserva la definición declarada,
argumentos efectivos (incluidos defaults), rutas resueltas y metadatos de assets.
`artifact_hashes` contiene hashes calculados una vez por archivo y ejecución;
`resources.*.sha256` conserva el valor declarado, incluso si todavía es `...`.
Estos dos datos no equivalen a certificar la adquisición de un recurso.

## Añadir componentes experimentales

Solo en los catálogos experimentales de confianza: duplica una entrada TOML, dale un `name` único y señala una factoría importable
`modulo:atributo`. `kwargs` contiene los argumentos de construcción. No hace falta
modificar el runner ni mantener un registro central. Ejemplo de otra parametrización:

```toml
[[diagnosers]]
name = "rules-strict"
factory = "ci_triage.diagnosis.rule_based_diagnoser:RuleBasedDiagnoser"
[diagnosers.kwargs]
min_strength = 0.8
min_margin = 0.25
```

Interfaces de los componentes:

- Tokenizador: `encode(text)` y `count_tokens(text)`; puede heredar de `Tokenizer`.
- Compresor: `compress_log(log, tokenizer, max_tokens) -> CompressedLog`.
- Diagnosticador: `classify(compressed_log) -> Diagnosis`.
- Política: `decide(diagnosis, *, head_sha, previous_attempts) -> Action`.
- Pipeline: `run(request) -> TriageResult`.

Los bloques de compresión usan posiciones inclusivas de base cero en `processed_log`;
las evidencias usan números de línea originales de base uno. El diagnóstico solo
puede citar líneas seleccionadas. La salida del pipeline debe devolver su texto literal.
`CompressedLog.render()` produce el texto numerado cuya longitud se contabiliza.

Pipeline experimental compuesto (formato anterior; no se usa para los pipelines de producción):

```toml
[[pipelines]]
name = "strict-pipeline"
factory = "ci_triage.pipeline:TriagePipeline"
compressor = "positive-rules"
diagnoser = "rules-strict"
policy = "rules"
[pipelines.model]
name = "rules"
version = "0.1.0"
```

La factoría recibe `compressor`, `classifier`, `policy`, `tokenizer`, `max_tokens` y
`model_info`, además de sus propios `kwargs`. Para un pipeline independiente, omite
las tres referencias; su factoría recibe exclusivamente sus `kwargs`.
Una suite que evalúe únicamente pipelines independientes puede omitir `tokenizer`.

Para añadir componentes de producción, usa el registro explícito descrito en
[configuración](../docs/configuration.md). No se aceptan factorías Python arbitrarias
en los nuevos TOML de pipeline. Los catálogos experimentales sí ejecutan código:
solo deben cargarse archivos de confianza.

## Reproducibilidad y resultados

Cada ejecución exige un directorio nuevo; no sobrescribe resultados. `results/`
está excluido de Git. Versiona el código, las configuraciones y las selecciones de IDs.

```text
results/<ejecución>/
  run.json
  summary.json
  summary.csv
  <etapa>/<experimento>/
    metrics.json
    predictions.jsonl
```

`run.json` guarda configuración resuelta, selección, semillas, hash del manifiesto,
huella de los datos, commit/estado de Git, hashes del código, versiones de paquetes,
plataforma y hashes de archivos externos declarados. Cada fila conserva los hashes
del log, la petición completa y la anotación. Se detectan cambios de datos o historial
entre experimentos y cambios del manifiesto durante la ejecución.

Declara pesos, prompts y demás archivos externos en `artifacts` de cada componente:

```toml
artifacts = ["${MODELS_DIR}/mi-modelo", "../prompts/diagnosis.txt"]
```

Las rutas relativas se resuelven desde el TOML. Se admiten variables de entorno,
`PROJECT_ROOT`, `MODELS_DIR`, `DATASETS_DIR` y `~`; los directorios se hashean
recursivamente. Solo se importan factorías y se exigen archivos de los experimentos
seleccionados. Usa las mismas rutas efectivas en los `kwargs` de tu factoría:
`artifacts` registra archivos, no los inyecta en el constructor ni descarga nada.

Se crean componentes nuevos por experimento; se fija la semilla al construirlos y
por muestra (derivada de semilla global + ID) para Python, NumPy y PyTorch si está
cargado. Componentes nuevos deben controlar sus generadores propios, decodificación,
revisiones y kernels deterministas. Conservar configuración, código y archivos permite
repetir el experimento; no garantiza igualdad de tiempos ni determinismo entre hardware
o servicios remotos. El estado dentro de un experimento sigue el orden del manifiesto.

Los errores por muestra se conservan con tipo y mensaje; no se convierten en
predicciones. El runner continúa con las demás muestras y termina con código **2**
si hay errores. Fallos de configuración, carga o integridad interrumpen la ejecución.
`run.json` distingue `completed`, `completed_with_errors` y `failed`.

## Interpretación de métricas

- Cada grupo informa muestras intentadas, correctas a nivel de ejecución y errores.
  Las métricas de calidad, coste y latencia se calculan sobre llamadas válidas:
  compara siempre también el número de errores y el conjunto de muestras.
- La reducción micro es `1 - suma(tokens_salida) / suma(tokens_entrada)`; la macro
  promedia reducciones por muestra. La salida incluye los números de línea. Identity
  conserva todo y puede superar el presupuesto o aumentar ligeramente los tokens.
  El recall de compresión mide conservación de evidencia anotada, no suficiencia
  diagnóstica completa. Una referencia vacía produce `null`.
- Macro-F1 se informa para las siete etiquetas y para las presentes en la referencia.
  Cobertura es la fracción de causas predichas distintas de `unknown`; la precisión
  selectiva es accuracy entre esas predicciones. `unknown` también es una clase real.
- La tasa de retry inseguro usa causas **de referencia** `test/type/build`, no
  predichas. Se informa el denominador y las violaciones de retry consecutivo para el
  mismo SHA. La comprobación del 3 % es empírica; queda indefinida si faltan fallos
  reales o hubo errores. El grupo `human_reviewed` usa solo anotaciones revisadas.
- Coincidir con la acción de referencia no demuestra resolución. No se ejecutan
  reintentos ni correcciones. El coste sigue el modelo del enunciado: retry 0,15 €
  (+3 € sobre fallos reales), escalate 1,20 €, needs-human 4 € y local-fix entre
  0,15 y 1,15 €. Se informa un intervalo por 100 casos. `local_fix_success_rate`
  permite un escenario hipotético explícito, nunca una tasa de éxito observada.
- En las tres primeras etapas, `latency_ms` suma las llamadas a los componentes
  utilizados, excluyendo carga, inicialización y scoring. También se guardan tiempos
  por componente. End-to-end mide `pipeline.run()` completo, sin HTTP ni cliente.
  No mide RAM/VRAM ni implementa timeouts o fallbacks ausentes en el pipeline.
  No atribuyas sus mediciones a esas garantías operativas.

## Visualizar

`notebooks/overview.ipynb` compara las cuatro etapas dentro de una ejecución.
`notebooks/diagnosis.ipynb` permite profundizar en matrices de confusión, evidencia,
errores y comparación de diagnósticos entre ejecuciones del formato actual.
Ambos leen resultados guardados, sin volver a ejecutar inferencia.

```bash
uv run --with jupyterlab jupyter lab evaluation/notebooks/overview.ipynb
```

### Rutas de instalación

Los datos y modelos se buscan por defecto en `~/.local/share/ci-triage/datasets`
y `~/.local/share/ci-triage/models`. Si existe `XDG_DATA_HOME`, sustituye
`~/.local/share`. `ARTIFACTS_DIR`, `DATASETS_DIR` y `MODELS_DIR` tienen prioridad.
No se mueven automáticamente archivos existentes: conserva tus variables de entorno
o apunta `ARTIFACTS_DIR` al directorio anterior para reutilizarlos.
El manifiesto de descarga predeterminado se distribuye en
`src/ci_triage/configs/assets.toml`; puede sustituirse con `CONFIGS_DIR` o `ASSETS_CONFIG`.
