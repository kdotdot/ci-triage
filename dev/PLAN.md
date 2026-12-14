# PLAN — ci-triage

## Objetivo

Determinar experimentalmente cuál es el sistema de menor complejidad capaz de reducir el coste del triage de CI sin esconder fallos reales ni incumplir las restricciones operativas de la prueba técnica de 540.

Documentos de referencia: `enunciado`, `data/DATASHEET.md` y `DECISIONS.md`.

### Restricciones y criterios de aceptación

- [ ] Inferencia completamente local, sin llamadas a APIs externas.
- [ ] Memoria del proceso ≤ 6 GB.
- [ ] Latencia p95 ≤ 10 s por log en el hardware admitido (Apple Silicon con 16 GB o Linux x86 con 16 GB sin GPU).
- [ ] Como máximo el 3 % de los fallos reales (`test`, `type`, `build`) recibe `retry`, medido respecto a las etiquetas de referencia, con sus limitaciones de verificación explícitas.
- [ ] No autorizar dos `retry` consecutivos para el mismo `headSha`.
- [ ] Modelo con licencia compatible con uso comercial.
- [ ] Evidencias literales, con número de línea original, máximo 20 líneas; resumen de máximo 500 caracteres.
- [ ] Fallback a `escalate` si el triage falla, excede el timeout o devuelve una respuesta inválida.
- [ ] Servicio CLI y HTTP compatibles con el contrato; cliente TypeScript con `CiTriagePort`.
- [ ] Instalación y ejecución del servicio en tres comandos o menos, con prerrequisitos documentados.
- [ ] `make eval` reproduce la tabla comparativa de las configuraciones exigidas.

## Estado de partida

Según `DATASHEET.md` y `DECISIONS.md`:

- [x] Adquirir logs públicos de GitHub Actions: 386 logs de 10 repositorios y varios ecosistemas, incluido TypeScript.
- [x] Definir taxonomía de siete causas y cuatro acciones, y criterios de anotación.
- [x] Etiquetar mediante un profesor y revisión humana: 128 anotaciones revisadas.
- [x] Curar el dataset e identificar familias diagnósticas.
- [x] Congelar TRAIN (289) y EVAL (97), preservando los componentes indivisibles detectados.
- [x] Documentar el origen, composición, etiquetado y limitaciones del dataset.
- [x] Definir la política de elegibilidad de acciones de referencia (v4).

El estado marcado se basa en los documentos, no en una auditoría del repositorio. Todas las tareas de implementación posteriores quedan pendientes de comprobar.

## Arquitectura objetivo

```text
CLI Python                  Cliente TypeScript (CiTriagePort)
    │                                  │ HTTP
    │                             FastAPI
    └───────────────┬──────────────────┘
                    ▼
              TriagePipeline
                    │
              Compressor
                    │
              Classifier
                    │
              DecisionPolicy
                    │
              TriageResult

Evaluation ───► reutiliza los mismos componentes y pipeline
Training   ───► produce los pesos del clasificador local
```

Python implementa el núcleo, la inferencia, el entrenamiento, la evaluación, HTTP y CLI. TypeScript implementa el cliente consumidor, valida respuestas y aplica el fallback ante errores o timeout. No se duplica la lógica diagnóstica ni la política de decisión entre lenguajes. Un único proceso de servicio es suficiente inicialmente.

Estructura propuesta (adaptar a los archivos existentes, sin reorganizar innecesariamente):

```text
ci-triage/
├── src/ci_triage/
│   ├── contracts.py
│   ├── pipeline.py
│   ├── compression/
│   ├── diagnosis/
│   ├── decision/
│   ├── api.py
│   └── cli.py
├── client/                 # Cliente TypeScript y tests
├── data/                   # Scripts existentes, DATASHEET.md
├── evaluation/             # Experimentos, métricas y runner
├── training/               # Preparación, ajuste y exportación
├── configs/                # Configuraciones y manifiesto de artefactos
├── scripts/                # Descarga y verificación
├── tests/                  # Unitarios, integración, fixtures
├── artifacts/              # Datos, modelos y resultados; gitignored
├── pyproject.toml
├── uv.lock
├── .python-version
├── Makefile
├── README.md
├── DECISIONS.md
└── PLAN.md
```

## Fase 1. Infraestructura y reproducibilidad

### Entorno

- [x] Inventariar el código actual y adaptar la estructura propuesta sin perder historial git.
- [x] Configurar el paquete Python, versión fijada, `pyproject.toml` y `uv.lock`.
- [ ] Separar dependencias de servicio/inferencia, evaluación, desarrollo y entrenamiento; no instalar GPU tooling en el entorno mínimo de inferencia.
- [x] Inicializar el cliente TypeScript con `package.json`, `package-lock.json`, TypeScript y Vitest; fijar versión de Node.
- [x] Configurar `.gitignore` para datos, pesos, caches, resultados locales y credenciales.
- [ ] Implementar el Makefile inicial: `help`, `deps`, `setup`, `data`, `models`, `verify`, `test`, `check`.
- [x] Documentar prerrequisitos y configuración de entorno; no depender de rutas absolutas del ordenador de desarrollo.

### Dataset distribuible

- [x] Preparar un snapshot exacto del dataset curado y spliteado, conservando logs, anotaciones, manifiestos, familias y auditorías; excluir información innecesaria o sensible.
- [x] Auditar secretos accidentales, datos personales y condiciones de redistribución; resolver cualquier incidencia antes de publicar y documentar cambios que afecten a las evidencias o al snapshot.
- [x] Empaquetar como `failed_gh_ci-v1.0.0.tar.gz` (o versión equivalente).
- [x] Calcular SHA-256 y fijarlo en `configs/assets.toml` junto con URL y versión.
- [x] Publicar el snapshot en GitHub Releases (p. ej., `dataset-v1.0.0`) y comprobar el acceso de los entrevistadores; si la redistribución no es viable, documentar una alternativa de acceso autorizada.
- [x] Implementar `scripts/download_dataset.py`: descarga idempotente, checksum, extracción segura y ubicación configurable.
- [ ] Comprobar integridad estructural, referencias, conteos, etiquetas y disjunción de componentes entre particiones.
- [x] Permitir usar un snapshot local ya descargado, sin acceso a red.
- [x] Probar `make data` en un directorio vacío y repetirlo para comprobar que no descarga de nuevo innecesariamente.

### Modelos y artefactos

- [x] Definir `configs/assets.toml` para versiones, revisiones inmutables, ubicaciones y checksums de modelos, dataset y demás artefactos necesarios.
- [ ] Preparar `scripts/download_models.py` y `scripts/verify_assets.py`; completar las entradas concretas al seleccionar y exportar los modelos (fase 6).
- [ ] Garantizar que `make setup` no requiere credenciales de entrenamiento ni del profesor para las operaciones locales; documentar autenticación de descarga si el repositorio o los artefactos son privados.

**Criterio de finalización:** el entorno y el snapshot de datos pueden instalarse en otra máquina sin reconstruir el dataset ni modificar las particiones; la descarga de modelos queda preparada para la fase 6.

## Fase 2. Contratos y arquitectura del núcleo

- [x] Implementar `Cause`, `Action`, `TriageRequest`, `TriageResult` y `previousAttempts` según el enunciado, con validación Pydantic.
- [x] Definir `CiMetadata`, `LogLine`, `CompressedLog` y `Diagnosis` como estructuras internas mínimas.
- [x] Definir interfaces `Compressor`, `Classifier` y `DecisionPolicy` mediante `Protocol` o alternativa equivalente sencilla.
- [x] Definir `Diagnosis` con causa, confianza, referencias de evidencia y descripción de causa raíz; incluir indicios estructurados de recuperabilidad/corrección/intervención humana solo si son necesarios para una política segura.
- [x] Implementar `TriagePipeline` con inyección de compresor, clasificador y política.
- [x] Construir `TriageResult` recuperando el texto literal del log original a partir de las referencias de evidencia.
- [ ] Fijar y documentar convención de numeración de líneas (coherente con las anotaciones), finales de línea y tratamiento de logs vacíos.
- [ ] Validar evidencias, límites de longitud, confianza, nombre/versión del modelo y latencia.
- [ ] Diseñar el comportamiento conservador ante excepciones, entradas insuficientes, salida inválida o presupuesto agotado; no inventar evidencia ni diagnóstico.
- [ ] Crear fixtures y clasificadores simulados para tests sin pesos ni red.
- [ ] Añadir tests unitarios del contrato y de la orquestación.

**Criterio de finalización:** un pipeline con componentes simulados devuelve un `TriageResult` válido y los tests verifican la trazabilidad y los límites del contrato.

## Fase 3. Baseline determinista

### Compresión

- [ ] Implementar `IdentityCompressor` como baseline sin compresión.
- [ ] Implementar `RegexCompressor` conservando líneas originales e identificadores; eliminar únicamente ruido identificado mediante reglas explícitas.
- [ ] Definir representación textual de entrada al clasificador con referencias de línea.
- [ ] Evaluar RTK como alternativa solo si se puede conservar o recuperar la trazabilidad de manera fiable; documentar su descarte si no satisface el contrato.
- [ ] Añadir tests para duplicados, líneas vacías, finales de línea, logs extensos y correspondencia literal de evidencias.
- [ ] Definir comportamiento para entradas que excedan la ventana de contexto, sin descartar muestras silenciosamente; contabilizar fallbacks y truncamientos si los hubiera.

### Diagnóstico

- [ ] Implementar `RuleClassifier` para las siete causas, con patrones explícitos, evidencias originales y abstención (`unknown`) ante ambigüedad.
- [ ] Definir precedencia y conflictos entre reglas; utilizar únicamente TRAIN para desarrollarlas.
- [ ] Documentar el significado de la confianza y evitar tratar puntuaciones heurísticas como probabilidades calibradas.
- [ ] Añadir tests de patrones positivos, negativos, conflictos y fallos ambiguos.

### Decisión

- [ ] Implementar `DecisionPolicy` determinista, separada del diagnóstico.
- [ ] Aplicar la matriz v4 de elegibilidad: `retry` solo para `infra`/`flaky`; `local-fix` solo para `lint`; `escalate` como fallback; `needs-human` únicamente si hay necesidad justificada.
- [ ] Exigir indicios de recuperabilidad antes de autorizar `retry` y respetar `previousAttempts` para el mismo SHA; si el historial es desconocido, escalar.
- [ ] Definir capacidades de `local-fix` como configuración explícita del consumidor, sin ampliar unilateralmente el contrato ni ejecutar cambios desde el triage.
- [ ] Exigir evidencia de una corrección mecánica segura y una capacidad efectiva antes de autorizar `local-fix`.
- [ ] Definir umbrales de confianza conservadores, ajustables solo sobre validación interna de TRAIN.
- [ ] Añadir tests de todas las combinaciones causa/acción, historial, capacidades, baja confianza e incertidumbre.

**Criterio de finalización:** un sistema determinista completo produce respuestas válidas, sin modelo neuronal ni APIs externas.

## Fase 4. Infraestructura experimental y evaluación de desarrollo

### Diseño y runner

- [ ] Mantener EVAL congelado y reservado para evaluación final; no utilizarlo para desarrollar reglas, prompts, seleccionar modelos, compresores o umbrales.
- [ ] Crear validación interna dentro de TRAIN, preservando los componentes indivisibles y procurando cobertura de clases (división FIT/VALIDATION o validación cruzada agrupada).
- [ ] Fijar semillas, manifiestos, identificadores y configuraciones de los experimentos; registrar la exposición previa conocida de muestras como limitación.
- [ ] Implementar carga del dataset y adaptación a `TriageRequest` usando solo metadatos disponibles al fallo; excluir etiquetas, familias y datos retrospectivos de las entradas de inferencia.
- [ ] Distinguir historial conocido vacío de historial desconocido; cualquier escenario hipotético de primer triage debe identificarse como tal, sin simularlo como dato observado.
- [ ] Implementar `evaluation/runner.py` reutilizando el pipeline real y permitiendo cambiar compresor, clasificador y política por configuración.
- [ ] Guardar predicciones por muestra, referencias, tiempos, errores, identificador de configuración y versión de código/artefactos; generar tablas a partir de esos resultados.
- [ ] Crear `make eval-dev` y comandos específicos de evaluación de componentes sobre validación.
- [ ] Añadir tests de métricas, costes, tratamiento de errores, agregación y reproducibilidad del runner.

### Experimento A — Compresión (RQ2)

- [ ] Comparar identidad, regex y RTK si resulta viable, manteniendo fijo el clasificador y la política.
- [ ] Medir reducción de bytes, líneas y tokens (indicando tokenizer), retención de evidencia anotada y latencia de compresión.
- [ ] Medir variación de macro-F1 y otras métricas diagnósticas para comprobar si la reducción conserva información útil.
- [ ] Registrar casos que excedan la ventana de contexto y comparar sobre conjuntos comunes además de la cobertura operativa total.
- [ ] Seleccionar el compresor mediante validación interna; documentar alternativas descartadas.

### Experimento B — Diagnóstico (RQ3–RQ5)

- [ ] Implementar métricas: macro-F1, accuracy, precision, recall, F1 por clase y matriz de confusión, con soporte por clase.
- [ ] Evaluar el baseline de reglas y registrar errores con consecuencias operativas distintas.
- [ ] Preparar comparación controlada con modelo local base, modelo ajustado y frontera (fase 6), manteniendo fijo el compresor seleccionado y el conjunto de comparación.

### Experimento C — Decisión (RQ1, RQ6)

- [ ] Implementar baseline `escalate` siempre: 120 €/100 fallos, 0 % de reintentos de fallos reales.
- [ ] Implementar modelo económico oficial sin cambiar sus penalizaciones: `retry` 0,15 € (+3 € si fallo real), `local-fix` 0,15 € (+1 € si no resuelve), `escalate` 1,20 €, `needs-human` 4 €.
- [ ] Medir coste por 100 fallos, tasa de `retry` sobre fallos reales, adecuación de `retry`, tasas de escalado, local-fix e intervención humana.
- [ ] Evaluar las políticas y umbrales sobre validación, usando los diagnósticos de los clasificadores.
- [ ] Construir una referencia oráculo con causas de referencia, manteniendo las restricciones operativas y sin asumir resoluciones efectivas.
- [ ] Declarar los supuestos o escenarios de éxito de `local-fix`; distinguir acciones recomendadas de intervenciones ejecutadas y no informar una tasa de resolución observada si no se ha medido.
- [ ] Documentar las anomalías de la función de coste y, opcionalmente, realizar un análisis de sensibilidad separado del coste oficial.

**Criterio de finalización:** `make eval-dev` genera un baseline cuantitativo y reproducible sin acceder a EVAL ni depender de un LLM.

## Fase 5. Integración del servicio

### Python

- [ ] Implementar CLI `ci-triage < log.txt` con salida JSON válida por stdout y diagnósticos operativos por stderr.
- [ ] Permitir proporcionar metadatos e historial en CLI; documentar los valores ausentes y su tratamiento conservador.
- [ ] Implementar FastAPI `POST /v1/triage` conforme al contrato.
- [ ] Cargar el modelo una vez por proceso cuando corresponda; permitir seleccionar backend/configuración sin cambiar el contrato.
- [ ] Establecer límites de entrada y presupuestos de ejecución compatibles con logs de varios MB; controlar concurrencia y uso de recursos sin multiplicar innecesariamente la memoria.
- [ ] Implementar y probar el manejo de errores y timeouts del servicio, incluyendo el control de trabajo de inferencia que continúe tras una cancelación si el backend lo requiere.
- [ ] Crear `make serve CONFIG=rules` y permitir seleccionar otras configuraciones.
- [ ] Añadir tests de integración CLI/HTTP y validación de esquemas.

### TypeScript

- [ ] Implementar tipos e interfaz `CiTriagePort` conforme al enunciado.
- [ ] Implementar cliente HTTP con `fetch`, timeout configurable y cancelación cuando proceda.
- [ ] Validar respuestas en tiempo de ejecución, no solo mediante tipos estáticos.
- [ ] Implementar fallback `escalate` ante timeout, error de red, error HTTP o respuesta inválida; utilizar causa `unknown` si no existe diagnóstico fiable y mantener un resultado válido sin inventar evidencias.
- [ ] Verificar compatibilidad Python/TypeScript mediante fixtures compartidos o esquema generado y pruebas de contrato.
- [ ] Añadir tests de éxito, timeout, error, respuesta inválida y fallback.
- [ ] Integrar los tests de ambos lenguajes en `make test` y las comprobaciones estáticas en `make check`.

**Criterio de finalización:** CLI, HTTP y cliente TypeScript funcionan con el baseline y cumplen el contrato y sus fallbacks sin modelos neuronales.

## Fase 6. Modelos neuronales y comparación incremental

### Modelo local base

- [ ] Seleccionar candidatos según licencia comercial, tamaño, contexto, capacidad diagnóstica y compatibilidad con el hardware de referencia.
- [ ] Elegir backend de inferencia y formato de pesos; verificar instalación nativa en los sistemas objetivo o documentar los límites comprobados.
- [ ] Implementar `LocalClassifier` con configuración intercambiable de modelo, pesos, prompt y parámetros de generación.
- [ ] Diseñar prompt y salida estructurada; validar las predicciones y aplicar fallback ante salidas inválidas.
- [ ] Definir presupuesto de tokens y política de exceso de contexto; incluir los fallbacks en las métricas.
- [ ] Evaluar el modelo base sobre validación interna de TRAIN y comparar contra reglas.
- [ ] Medir latencia y memoria preliminares en hardware local.

### Ajuste del modelo

- [ ] Preparar ejemplos de entrenamiento exclusivamente con la partición de ajuste autorizada, usando entradas equivalentes a las de inferencia y anotaciones como objetivos.
- [ ] Elegir y justificar método de ajuste (p. ej., LoRA/QLoRA si resulta apropiado); registrar hiperparámetros, semillas, datos, hardware y horas de GPU.
- [ ] Implementar `training/prepare_dataset.py`, `train.py` y `export.py` o equivalentes.
- [ ] Ajustar el modelo y seleccionar configuraciones con validación interna de TRAIN, no con EVAL.
- [ ] Exportar pesos/adaptadores al formato de inferencia y comprobar su funcionamiento local.
- [ ] Evaluar modelo ajustado con el mismo protocolo, compresor y política que el modelo base; cuantificar el valor incremental del ajuste.
- [ ] Publicar o fijar pesos base/ajustados con revisiones y checksums; completar `make models` y verificar descarga en una máquina limpia.

### Referencia frontera

- [ ] Implementar `FrontierClassifier` solo dentro del entorno experimental, sin dependencia operativa del servicio local.
- [ ] Elegir y documentar modelo, versión, prompt, parámetros, fecha y coste; considerar el posible sesgo si coincide con el profesor de etiquetado.
- [ ] Definir muestra de evaluación reproducible si el coste impide ejecutar todos los logs; reservar la ejecución final sobre EVAL para la fase 7.
- [ ] Implementar `make eval-frontier` con credenciales explícitas y sin enviar logs fuera de la máquina desde el servicio de producción.
- [ ] Preparar almacenamiento de predicciones frontera con hashes de entrada, identificadores de muestras y configuración para reproducir métricas sin API key.

### Variante híbrida (opcional, solo si está justificada)

- [ ] Evaluar reglas como vía rápida y modelo local como fallback para casos no resueltos con suficiente confianza.
- [ ] Comparar el beneficio incremental en coste, seguridad, latencia y memoria contra la mejor configuración individual.

**Criterio de finalización:** se puede ejecutar localmente el modelo base y el ajustado cambiando la configuración, y existe una comparación de desarrollo que permite seleccionar candidatos para evaluación final.

## Fase 7. Evaluación final, portabilidad y entrega

### Congelación y evaluación end-to-end

- [ ] Congelar compresor, prompts, pesos, reglas, política, umbrales, semillas y muestra frontera antes de examinar resultados de EVAL.
- [ ] Ejecutar sobre EVAL las cuatro configuraciones exigidas: reglas, local con prompting, local ajustado y frontera (muestra si es necesario), más el baseline de escalar siempre.
- [ ] Generar y distribuir las predicciones frontera almacenadas; distinguirlas claramente de las inferencias realizadas en el momento por `make eval`.
- [ ] Comparar las configuraciones sobre el mismo conjunto de muestras; si frontera usa una submuestra, añadir comparación específica sobre esa submuestra y publicar tamaños de muestra.
- [ ] Generar tabla principal con macro-F1, coste/100, tasa de retry en fallos reales, tasa de escalado, p95 y RAM pico; añadir métricas de compresión, fallbacks y soporte en tablas auxiliares.
- [ ] Registrar latencia end-to-end y memoria pico con un protocolo documentado (hardware, SO, versiones, calentamiento, concurrencia, alcance de procesos y unidades); no mezclar latencias remotas con las locales.
- [ ] Informar cumplimiento empírico del 3 %, número de fallos reales y reintentos incorrectos, intervalos de incertidumbre y resultados separados para etiquetas revisadas si procede.
- [ ] Reconocer que EVAL contiene solo 50 fallos reales (18 revisados): incluso 0/50 no certifica una tasa poblacional inferior al 3 %; el límite unilateral exacto al 95 % sería 5,82 % bajo independencia.
- [ ] No modificar configuraciones a partir de los resultados finales; cualquier nueva iteración requiere dejar constancia de la exposición a EVAL y, para una nueva evaluación independiente, nuevos datos.
- [ ] Guardar resultados, manifiestos y metadatos de las ejecuciones finales para reproducibilidad.

### Portabilidad

- [ ] Verificar instalación desde cero en otra máquina (o entorno limpio) con snapshot y pesos fijados.
- [ ] Comprobar `make setup`, `make test`, `make serve`, CLI y `make eval` siguiendo únicamente el README.
- [ ] Comprobar inferencia local sin red después de la instalación.
- [ ] Comprobar `make eval` sin API key, usando las predicciones frontera versionadas; `make eval-frontier` debe permitir una nueva ejecución explícita.
- [ ] Verificar acceso de los entrevistadores a repositorio, dataset, modelos y predicciones almacenadas.
- [ ] Probar en el hardware exigido disponible; indicar qué plataformas no se han probado y cualquier desviación de memoria/latencia.

### Documentación y defensa

- [ ] Completar `README.md`: prerrequisitos, tres comandos para iniciar el servicio, evaluación, CLI, HTTP, cliente y configuración.
- [ ] Actualizar `DATASHEET.md` con versión distribuida, acceso, checksums y cambios respecto al snapshot original si los hubiera.
- [ ] Completar `DECISIONS.md`: alternativas descartadas, resultados por RQ/hipótesis, limitaciones, coste, licencias, horas de GPU y recomendación final de producción con condiciones.
- [ ] Documentar que el ahorro estimado no demuestra resolución real ni ahorro empresarial neto, y que no se ha evaluado la información resolutiva si queda fuera del alcance.
- [ ] Exportar logs de sesiones con IA, evitando divulgar credenciales u otros secretos.
- [ ] Entregar el repositorio git con historial completo, sin squash.
- [ ] Preparar presentación de 15 minutos y entorno local para la defensa y el requisito nuevo.

**Criterio de finalización:** un tercero puede reproducir los experimentos y ejecutar el servicio siguiendo el README; las conclusiones distinguen resultados medidos, supuestos, limitaciones y requisitos no alcanzados.

## Makefile: interfaz prevista

| Comando | Función | Fase |
|---|---|---|
| `make help` | Mostrar comandos disponibles | 1 |
| `make deps` | Instalar dependencias con lockfiles (`uv sync --locked`, `npm ci`) | 1 |
| `make data` | Descargar y verificar snapshot del dataset | 1 |
| `make models` | Descargar/verificar modelos fijados | 1, 6 |
| `make setup` | Instalar dependencias y obtener artefactos necesarios, incluidas predicciones frontera para evaluación final cuando estén disponibles | 1, 7 |
| `make verify` | Verificar integridad de artefactos | 1, 6 |
| `make test` | Tests Python y TypeScript, sin red ni pesos por defecto | 2, 5 |
| `make check` | Lint y comprobaciones estáticas | 1, 5 |
| `make eval-dev` | Evaluación sobre validación interna de TRAIN | 4 |
| `make eval-compression` | Evaluación de compresión sobre validación | 4 |
| `make eval-diagnosis` | Evaluación diagnóstica sobre validación | 4 |
| `make eval-decision` | Evaluación de políticas sobre validación | 4 |
| `make serve CONFIG=rules` | Iniciar HTTP con configuración seleccionada | 5 |
| `make train` | Ajuste del modelo (entorno de entrenamiento separado) | 6 |
| `make export-model` | Exportar pesos/adaptadores para inferencia | 6 |
| `make eval-frontier` | Ejecutar referencia remota explícitamente, con credenciales | 6 |
| `make eval` | Evaluación final reproducible sobre EVAL | 7 |
| `make clean` | Limpiar temporales sin eliminar datos, pesos o resultados finales versionados | 1–7 |

Make coordina comandos; la lógica de descarga, validación y experimentación vive en Python. Los targets deben fallar con mensajes claros cuando falten prerrequisitos o artefactos y evitar descargas implícitas durante la inferencia o evaluación local. No es necesario implementar todos los targets al inicio.

### Experiencia de instalación objetivo

Prerrequisitos documentados: Git, Make, uv, Node/npm y herramientas del sistema necesarias para el backend seleccionado. Se requiere red para la instalación inicial y acceso autorizado a los artefactos.

Servicio HTTP:

```bash
git clone <repository-url> && cd ci-triage
make setup
make serve CONFIG=local_tuned
```

Evaluación:

```bash
git clone <repository-url> && cd ci-triage
make setup
make eval
```

CLI, después de la instalación:

```bash
uv run --no-sync ci-triage < log.txt
```

## Prioridades y decisiones pendientes

- [ ] **P0:** completar fases 1–4 para disponer de un sistema experimental mínimo: dataset versionado, contratos, compresor, reglas, política y evaluador.
- [ ] **P0:** completar integración y comparación exigida de modelos; preservar seguridad, contrato y reproducibilidad antes de optimizar complejidad.
- [ ] **P0:** decidir estrategia de validación interna agrupada teniendo en cuenta las clases minoritarias.
- [ ] **P0:** decidir cómo representar historial desconocido y capacidades de local-fix sin contradecir el contrato público.
- [ ] **P0:** definir proxy/escenarios de éxito para local-fix y su efecto en el coste oficial.
- [ ] **P0:** confirmar permisos de redistribución y acceso a artefactos.
- [ ] **P1:** seleccionar modelo, backend, método de ajuste y umbrales mediante resultados de desarrollo.
- [ ] **P1:** determinar criterio de ahorro suficiente; reportar ahorro frente a escalar siempre y frente a reglas, sin inventar un umbral empresarial.
- [ ] **P2 (opcional):** variante híbrida, RTK si es viable y análisis de sensibilidad ampliado.
- [ ] **Fuera de alcance inicial:** ejecutar correcciones reales de código, evaluar capacidad resolutiva del resumen, introducir microservicios, DVC u orquestadores complejos sin necesidad demostrada.

Si no se completa alguna parte, priorizar el sistema funcional, la evaluación honesta y la trazabilidad; justificar los requisitos pendientes en `DECISIONS.md`, tal como permite el enunciado.
