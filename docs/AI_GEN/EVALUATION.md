# Evaluación de pipelines de producción

`make eval` compara `positive-rules`, `qwen3-base` y `qwen3-tuned`, definidos en
`configs/production.toml`. Ejecuta el mismo `pipeline.run()` que usa el servicio,
una vez por muestra, con modelos cargados y liberados secuencialmente. Ya no hay
matrices de componentes ni modos `compression`, `diagnosis`, `decision` o `--stage`.
La exportación LoRA genera una suite del mismo formato con sus dos pipelines.

## Ejecutar y desarrollar

```bash
uv sync --locked --group eval --extra inference
make eval EVAL_OUTPUT=evaluation/results/production_train_v1
```

Los modelos y datos deben estar instalados localmente. `DATASETS_DIR` y `MODELS_DIR`
conservan su contrato habitual. No se descargan modelos ni se hacen llamadas remotas.
TRAIN es el split de desarrollo; reserva `EVAL_SPLIT=eval` para la evaluación final.
La barra `tqdm` aparece en stderr cuando hay terminal; usa `--progress` o
`--no-progress` para forzar su comportamiento. Al terminar se imprime la tabla.

Para desarrollar con una selección fija de IDs, guardada como array JSON:

```bash
make eval EVAL_OUTPUT=evaluation/results/dev_rules \
  EVAL_ARGS='--experiment positive-rules --sample-ids seleccion.json'
```

`--experiment` acepta nombres de pipeline y puede repetirse. Los IDs se filtran en
el manifiesto **antes** de leer logs, anotaciones o historial. El orden siempre es
el del manifiesto. Se rechazan IDs ausentes, vacíos o duplicados.

El runner prepara una instantánea temporal en SQLite: lee y calcula los hashes de
las muestras seleccionadas una sola vez y reutiliza esa entrada congelada para todos
los pipelines. Mantiene un log a la vez en memoria; necesita espacio temporal en
disco proporcional a la selección. La instantánea se elimina al salir.

El historial debe elegirse explícitamente: `make eval` usa
`--assume-first-triage`, con historial vacío **sintético**. Para proporcionar historial
fiable de decisiones de triage usa `EVAL_HISTORY='--history history.json'`, un objeto
`sampleId -> previousAttempts`. Solo necesita entradas para los IDs seleccionados.
Los reintentos retrospectivos de GitHub no se convierten en historial de triage.
Las anotaciones nunca entran en la petición al modelo.

## Interrupción y reanudación

Cada predicción se escribe, vacía y sincroniza a disco inmediatamente. Un error
normal de una muestra se guarda y la evaluación continúa; el comando termina con
código 2 si hubo errores. Una interrupción conserva el progreso.

Repite el mismo comando, directorio y selección añadiendo `--resume`:

```bash
make eval EVAL_OUTPUT=evaluation/results/production_train_v1 EVAL_ARGS='--resume'
```

Se verifican datos, anotaciones, historial efectivo, configuración resuelta, semilla,
código, entorno y hashes reales de los modelos antes de reutilizar predicciones.
Se comprueban también los checksums, IDs y orden de las filas guardadas. Solo se puede
descartar una última línea incompleta tras una escritura interrumpida. Un directorio
ocupado por otro runner se rechaza.

Las filas con errores también se conservan; para repetirlas usa una nueva ejecución.
Los pipelines ya completos no se cargan. Las latencias guardadas se mantienen y las
sesiones de medición se identifican: **reanudar no produce un benchmark nuevo**.
Para medir de nuevo p95 y memoria, usa otro directorio y ejecuta todos los casos.
El backend debe conservar determinismo por petición; la semilla global no sustituye
al control de generadores internos de otros componentes.

## Informes sin inferencia

```bash
uv run --no-sync python -m evaluation.report evaluation/results/production_train_v1
uv run --no-sync python -m evaluation.report evaluation/results/production_train_v1 \
  --local-fix-success-rate 0.8
```

Regenera métricas y tablas desde las predicciones, sin cargar modelos, logs originales
ni configuración externa. No modifica las predicciones. También admite ejecuciones
interrumpidas: las marca incompletas y no afirma cumplimiento de las restricciones.
Si la última línea está incompleta, primero reanuda para recuperar el archivo.

```text
results/<ejecución>/
  run.json
  summary.json
  summary.csv
  end_to_end/<pipeline>/
    experiment.json
    predictions.jsonl
    metrics.json
```

El formato es `schema_version = 3`; las ejecuciones antiguas se conservan, pero no se
pueden reanudar ni regenerar con este runner. `run.json` registra selección, huella de
la instantánea, configuración, código/modelos, plataforma, paquetes y sesiones.
`experiment.json` conserva inicialización por sesión y memoria máxima observada.
Los informes separan `all`, `human_reviewed` (verified/corrected) y `unreviewed`.
La fila analítica `always-escalate` no ejecuta modelos ni atribuye latencia medida.

## Métricas e interpretación

- Calidad: accuracy, macro-F1 sobre las siete clases y sobre las presentes,
  precision/recall/F1 por clase, matriz de confusión, cobertura distinta de `unknown`
  y accuracy selectiva. Evidencia: precision, recall y F1 de números de línea. Se
  comprueba que toda evidencia de salida sea texto literal del log original.
- Compresión: tokens originales/finales con el vocabulario efectivo, reducción micro
  `1 - suma(salida)/suma(entrada)` y macro, líneas/caracteres, presupuesto y recall de
  evidencia conservada. Se observa la compresión real del pipeline; no se repite.
  Los conteos adicionales para scoring se hacen después del intervalo de inferencia.
  Esto mide la entrada al diagnosticador local, no la suficiencia del resumen para
  que un agente resuelva el fallo.
- Decisión: frecuencias, coincidencia con la referencia, reintentos consecutivos para
  el mismo SHA y acciones incompatibles con la causa predicha.
- Seguridad: `retry` sobre causas **anotadas** test/type/build dividido entre los
  fallos de esas clases evaluados. El límite es 3 %. Se muestra el denominador; la
  comprobación queda indefinida si no hay fallos reales, hay errores o falta completar
  la selección. Es una comprobación empírica, no una garantía poblacional.
- Coste: retry 0,15 € (+3 € sobre test/type/build), escalate 1,20 €, needs-human 4 €.
  Local-fix cuesta entre 0,15 y 1,15 € porque no se ejecuta la corrección. El escenario
  opcional usa `0,15 + (1 - p)`; `p` es un supuesto, no éxito observado. Coste por 100:
  `100 * media(coste)`. Escalar siempre cuesta 120 €. Los tokens no cambian estas
  tarifas. No se mide resolución real ni éxito de local-fix.
- Rendimiento: media/p50/p95/máximo de `pipeline.run`, y tiempos de compresión,
  diagnóstico, decisión, observación y scoring. Preparación, hashes e inicialización
  se registran aparte. La latencia no incluye HTTP/cliente ni impone un timeout.
- Memoria: RSS del proceso completo, muestreada cada 20 ms y entre muestras, incluyendo
  inicialización. Puede perder picos más breves y conserva memoria del intérprete;
  no es una medida exclusiva de pesos ni de VRAM. La tabla compara el pico observado
  con 6 GB decimales y p95 con 10 s. Debe ejecutarse en el hardware del enunciado.

Calidad, costes y latencias usan llamadas válidas; consulta siempre N y errores.
El runner llama directamente al pipeline: no convierte errores en el fallback del
servicio. Los errores impiden afirmar cumplimiento de seguridad o latencia.

## Comparar los tres compresores con un modelo frontera

`make eval-frontier` prepara las entradas **sin red por defecto**. Usa el tokenizador
GGUF de `positive-rules` en modo vocabulario. El ensayo local no requiere clave,
no genera predicciones y muestra tokens del log numerado según Qwen. El proveedor
puede usar otro tokenizador y además recibe el prompt, el JSON y el esquema.

```bash
make eval-frontier EVAL_SPLIT=train EVAL_ARGS='--dry-run --limit 5'
make eval-frontier EVAL_SPLIT=eval EVAL_ARGS='--dry-run'
```

| Experimento | Compresor | Entrada |
|---|---|---|
| `identity-frontier` | `IdentityCompressor` | Todas las líneas numeradas, sin normalización ni recorte |
| `head-tail-frontier` | `BaseCompressor` | Inicio y final normalizados, hasta 4096 tokens |
| `positive-frontier` | `PositiveRuleCompressor` | Selección por reglas, hasta 4096 tokens |

En cada caso se serializa el mismo `TriageRequest` con sus alias públicos. Solo
cambia `log`. El modelo recibe `repo`, `ciProvider`, `headSha`, `jobName`, `log` y
`previousAttempts`. Las anotaciones, el ID de muestra y los metadatos de revisión
quedan fuera. Se conserva la numeración original. Solo se aceptan evidencias
visibles, únicas y ordenadas. El evaluador recupera su texto literal del log y
puntúa la acción propuesta, incluidas posibles infracciones de la política.

El bloque `[frontier]` de `configs/production.toml` fija el modelo, el presupuesto
de compresión y el límite de salida. Las tres variantes comparten el prompt
`prompts/frontier_triage_v1.md` y los parámetros de generación. El modelo por
defecto coincide con el profesor de `data/003-openrouter-label-dataset.py`.
Prioriza `human_reviewed` al interpretar los resultados. Para usar otro modelo,
añade `--model PROVEEDOR/MODELO` al generador y usa otro directorio de referencias.

### Generación remota opcional

Solo `--send` envía datos a OpenRouter y puede generar cargos. Requiere
`OPENROUTER_API_KEY` en el entorno. Revisa antes si los logs, metadatos e
historial pueden salir del equipo. Identity puede superar el contexto del modelo.
`--max-log-tokens N` omite las entradas que excedan N tokens locales y las marca
como `log_token_limit`. Usa el mismo límite en el ensayo para anticipar las
exclusiones. Sin esa opción se intenta enviar el log completo de Identity.

```bash
# Ejemplos con coste. Cada muestra puede generar tres llamadas.
make eval-frontier EVAL_SPLIT=train EVAL_ARGS='--send --limit 5 --frontier-dir evaluation/references/pilot'
make eval-frontier EVAL_SPLIT=eval EVAL_ARGS='--send'
```

El generador guarda `run.json` y `predictions.jsonl` en
`evaluation/references/<split>/` o en la ruta exacta de `--frontier-dir`.
Guarda hashes, modelo, proveedor, consumo, tiempos, evidencias y resultados.
Repite el comando para reanudar con los mismos datos, historial y parámetros.
Cada fila guardada se reutiliza, incluidos errores y omisiones. Los códigos
401, 402, 403 y 429 detienen la ejecución y dejan esa petición pendiente.
Una interrupción entre el envío y la escritura puede causar un cobro duplicado
al reanudar. Las filas con error terminan la ejecución con código 2 y quedan
disponibles para el informe. Para cambiar el experimento elige otra ruta.

### Puntuación local

`make eval` incorpora las referencias del split cuando encuentra su `run.json`.
Comprueba que se completaron las tres variantes y que coinciden los hashes de
las peticiones originales. Usa el mismo `EVAL_HISTORY` en ambos comandos.
`--no-frontier` permite evaluar solo los pipelines locales y `--frontier-only`
puntúa las referencias sin cargar modelos. Ambas opciones funcionan sin red.

```bash
make eval EVAL_SPLIT=eval EVAL_OUTPUT=evaluation/results/frontier_eval EVAL_ARGS='--frontier-only'
make eval EVAL_SPLIT=eval EVAL_OUTPUT=evaluation/results/combined_eval
```

`summary.csv` y `summary.json` separan el coste de las acciones en euros por
100 casos del consumo de la API en créditos. Si faltan datos de uso, el total
correspondiente queda en `null`. Los subtotales conocidos aparecen en
`metrics.json`, incluidos los consumos de respuestas inválidas. El p95 remoto
se informa por separado del p95 local.

`frontier_comparison.csv` y `frontier_comparison.json` comparan cada compresor
con Identity sobre los mismos casos válidos en las tres variantes. Si el proveedor
devuelve modelos distintos para un mismo caso, el informe lo excluye de la
comparación y lo contabiliza en `model_mismatches`. Las tablas incluyen
el número de exclusiones, diferencias de accuracy y macro-F1 (variante menos
Identity), acuerdos de causa y acción, aciertos perdidos y recuperados, y ahorro
de tokens de entrada y créditos (Identity menos variante). Cada ahorro indica
cuántos pares tienen consumo conocido. Revisa las exclusiones porque los logs
más largos pueden quedar fuera de la comparación. Los informes distinguen
`all`, `human_reviewed` y `unreviewed`.

## Referencia individual compatible con el formato anterior

El enunciado pide una cuarta referencia. Se admite un archivo externo de predicciones
obtenidas previamente, sin llamar a APIs durante `make eval`. No se incluyen resultados
inventados. Añade esta clave al nivel raíz de `production.toml`, antes de `[frontier]`.
Tiene prioridad sobre la detección automática del directorio.

```toml
frontier_reference = "../references/frontier.json"
```

Formato del archivo:

```json
{
  "model": {"name": "modelo-usado", "version": "revision-exacta"},
  "prompt_version": "triage-v1",
  "samples": [{
    "sampleId": "id-del-manifiesto",
    "request_sha256": "sha256-de-la-peticion-canonica",
    "result": {
      "cause": "type", "action": "escalate", "confidence": 0.9,
      "evidence": [{"line": 2, "text": "texto literal de la línea 2"}],
      "summary": "Error de tipos", "latencyMs": 0,
      "model": {"name": "modelo-usado", "version": "revision-exacta"}
    }
  }]
}
```

El hash es SHA-256 de los bytes UTF-8 de
`evaluation.storage.canonical(request.model_dump(mode="json", by_alias=True))`.
También se guarda en cada predicción local. Debe tener 64 caracteres hexadecimales.
Se valida el modelo, duplicados, contrato, evidencia literal y correspondencia de la
petición; el hash identifica la entrada, no demuestra independencia del etiquetado.
Evalúa contra etiquetas verificadas y documenta cómo obtuviste esta referencia.

Se usa la intersección con la selección actual; una intersección vacía es un error.
Los pipelines locales tienen un grupo adicional `frontier_subset` para comparar el
mismo conjunto. La referencia no recibe latencia ni memoria local ficticias.

## Evaluacion modelo frontera
```
make eval-frontier EVAL_SPLIT=eval \
  EVAL_ARGS='--send --frontier-dir evaluation/references/flash-lite --model google/gemini-3.5-flash-lite'
```

```
make eval EVAL_SPLIT=eval \
  EVAL_OUTPUT=evaluation/results/flash-lite \
  EVAL_ARGS='--frontier-only --frontier-dir evaluation/references/flash-lite'
```

## Notebooks

`notebooks/overview.ipynb` compara calidad, coste, seguridad, compresión y rendimiento.
`notebooks/diagnosis.ipynb` explora matrices de confusión, evidencia y errores. Ambos
leen resultados sin repetir inferencia. Las selecciones históricas en `splits/diagnosis`
no se consumen automáticamente: usa sus IDs explícitamente si necesitas reproducirlas.
