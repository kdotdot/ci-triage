# Manual CI annotation

Interfaz web local para el etiquetado humano del dataset CI. Python 3.10+ y un navegador. Sin instalaciones adicionales, API externa ni carga de modelos.

## Inicio

Coloca `manual_labeler.py` donde prefieras y ejecuta:

```bash
python manual_labeler.py --split train
```

Utiliza `DATASETS_DIR` y lee exclusivamente `raw_gh_logs/audit/splits/train_manifest.jsonl` y `train_teacher_metadata.jsonl`. Si tu nueva versión del split se encuentra en otro directorio:

```bash
python manual_labeler.py --split train --splits-dir "$DATASETS_DIR/raw_gh_logs/audit/splits_v2"
```

También puedes pasar `--datasets-dir /ruta/al/dataset`. El navegador se abre automáticamente; si no ocurre, copia la URL exacta impresa en el terminal. `Ctrl+C` cierra el servidor. La URL contiene un token aleatorio de acceso local; no es necesario compartirla. `--port 0` selecciona un puerto disponible. `--no-browser` impide abrir el navegador automáticamente.

## Flujo de etiquetado

1. Selecciona una muestra pendiente. El orden inicial es aleatorio reproducible (`--seed 42`); puedes filtrar por repositorio.
2. Consulta el log original completo por páginas de 200 líneas. Busca texto literal en todo el log (sin distinguir mayúsculas), navega al principio/final o salta a una línea concreta.
3. Selecciona líneas de evidencia pulsando sus números o añádelas como números/rangos. Pulsa una ficha de evidencia para saltar a ella; × la elimina. No hay preprocesamiento ni eliminación de líneas.
4. Selecciona `cause` y `action`. Escribe `rootCause` en inglés (máximo 500 caracteres) o déjalo vacío para `null`. Puedes guardar `evidenceLines: []` si no existe evidencia útil en el log.
5. Pulsa **Guardar y siguiente**. El progreso se calcula a partir de los registros guardados. Para editar una anotación manual, selecciona el filtro **Anotadas**. `Ctrl+S` guarda. Los cambios aún no guardados no persisten al cerrar el programa.

Los metadatos directos y retrospectivos aparecen separados. El historial de GitHub no equivale a decisiones previas de ci-triage. La guía rápida resume el prompt v3, pero no sustituye a la guía de anotación.

## Escenario de decisión

Por defecto `previousAttempts = null`: el historial real de decisiones es desconocido y `retry` queda deshabilitado. Si todo el benchmark utiliza el supuesto explícito de primer triage, inicia la sesión con:

```bash
python manual_labeler.py --split train --first-triage
```

No significa que no haya reintentos históricos de GitHub. `retry` solo se habilita para `flaky`/`infra` bajo ese supuesto. `local-fix` solo se habilita para `lint` si se proporciona `--local-fix-capabilities /ruta/capabilities.json`, un mapa de ID de muestra a lista de capacidades explícitamente verificadas. No se habilitan acciones baratas con truncado conocido. La evaluación semántica de que una acción está realmente justificada corresponde al anotador. Mantén el mismo escenario que el etiquetador automático y documenta los flags utilizados; el esquema de anotación no guarda el escenario.

## Almacenamiento y seguridad de datos

Por defecto, `$DATASETS_DIR/raw_gh_logs/annotations/`. Un JSON por muestra, mismo nombre de archivo que `003-ai-label-dataset.py` (slug + 16 caracteres del SHA-256 del ID), con los siete campos de `AnnotationRecord`, `schemaVersion: "1.0"`, `modelName: null`, `promptVersion: null` y `reviewStatus: "verified"`. No se añade ningún campo. `createdAt` corresponde al guardado UTC. Cada escritura se publica de forma atómica; las nuevas anotaciones no reemplazan archivos existentes. Las anotaciones manuales verificadas pueden editarse con confirmación en la interfaz. Evita ejecutar varios procesos de escritura sobre la misma carpeta simultáneamente.

Los registros de profesores o con otro estado se protegen: no se muestran sus etiquetas ni se sobrescriben. Para una anotación independiente sobre una muestra ya etiquetada, inicia con `--output-dir "$DATASETS_DIR/raw_gh_logs/annotations/manual"` (u otra carpeta separada). El etiquetador automático debe apuntar a la misma carpeta de anotaciones si quieres que omita las ya etiquetadas; no fusiona carpetas automáticamente.

Se exige un único job-log por `(repo, runId)` en el manifiesto activo, coincidencia de IDs/metadatos y SHA-256 y número de líneas válidos. Solo se cargan muestras `valid` salvo `--include-suspect`. El original se vuelve a verificar al guardar. No se alteran los logs ni el manifiesto. Las líneas son físicas, delimitadas por LF (CRLF cuenta como una línea); no se inventa una línea al final de un archivo terminado en LF.

El servidor escucha exclusivamente en `127.0.0.1`. El navegador recibe páginas, mientras el servidor carga un log completo en memoria para permitir búsquedas. Los logs se tratan como texto, nunca como HTML ejecutable. No se usan recursos de terceros.

## DEV y EVAL

Por defecto se abre solo TRAIN. `--split dev` o `--split eval` abren esas particiones explícitamente. No utilices EVAL para descubrir patrones o ajustar el modelo. Conserva los splits congelados.

## Pruebas

```bash
python -m unittest -v test_manual_labeler.py
```

Pruebas con fixtures sintéticos: líneas físicas, búsqueda, paginación, guardado y reanudación, protección de registros del profesor, validación de evidencias y política, modificación del log y duplicados por run. La API HTTP se verificó localmente y el JavaScript pasó la comprobación sintáctica. El entorno de ejecución bloqueó la navegación de Chromium a localhost, por lo que queda pendiente la prueba visual e interactiva completa en tu navegador.
