# Continuación de ci-triage: cierre de objetivos de PLAN_HUMAN.md

## FASE 0. Evaluar qué objetivos ya están cumplidos

Esta evaluación parte de `dev/PLAN_HUMAN.md`, del código disponible y de la
implementación descrita en `IMPLEMENTATION_REPORT.md`. Las casillas del plan humano
no reflejan por sí solas el estado actual. No volver a implementar funcionalidades
ya resueltas ni considerar que disponer de código demuestra resultados empíricos.

Estados utilizados:

- **Cumplido:** implementación o evidencia concreta disponible dentro del alcance indicado.
- **Parcial:** existe parte del resultado, pero falta integración, documentación o validación.
- **Pendiente:** falta implementar o ejecutar el trabajo.
- **No verificado:** no hay evidencia suficiente para afirmar que se ha completado.

### 0.1. Evaluación inicial de todos los objetivos

| Objetivo de PLAN_HUMAN.md | Estado actual | Evidencia y trabajo restante |
|---|---|---|
| Añadir Qwen3 sin fine-tuning como diagnosticador | Cumplido en código | `LlamaCppDiagnoser` y `qwen3-base.toml` existen. Falta la comprobación de entrega con los pesos congelados reales; los tests de la configuración utilizan backends simulados. |
| Añadir Qwen3 con fine-tuning como diagnosticador | Cumplido en código; entrenamiento registrado | `qwen3-tuned.toml`, entrenamiento LoRA y exportación comparable existen. Verificar que los GGUF que se entreguen corresponden a esa ejecución, sin repetir el entrenamiento. |
| Indicar horas de GPU | Cumplido como registro local; parcial como documentación de entrega | `artifacts/sft/training.json` registra `gpu_hours_training_wall_time = 0.08657194268527746` en una NVIDIA GeForce RTX 3080 Ti: aproximadamente 5,19 minutos. Publicar una síntesis trazable en la documentación final. No presentarlo como consumo total de todos los experimentos ni incluir exportación/preparación sin registros que lo respalden. |
| Congelar modelos, publicar release y descargar modelos | Parcial | El manifiesto declara `models-v1.0.0` y los dos nombres GGUF; existen exportación y referencias simbólicas. URL y SHA-256 siguen siendo `...`; faltan descarga/verificación y evidencia de publicación. |
| Añadir modelo frontera como diagnosticador | Pendiente | Hay infraestructura de etiquetado remoto, pero no un diagnosticador experimental integrado en la comparación final. No confundir profesor de etiquetas con referencia evaluada. |
| Revisar todo el código y los bugs | Parcial | Se ha revisado y probado la refactorización de configuración. No se ha completado una auditoría global; el informe anterior registra 209 incidencias de lint fuera de los archivos afectados. |
| No decidir retry dos veces seguidas para el mismo headSha | Cumplido en la política actual y con tests | `RuleBasedDecisionPolicy` es más conservadora: impide otro retry si el historial contiene cualquier retry para ese SHA. Preservar esta semántica y ampliar los casos de contrato si se modifica la integración. |
| Fallo o timeout del triage implica escalate en el cliente, sin bloquear al llamador | Parcial | CLI/HTTP convierten excepciones de ejecución en `unknown/escalate`. No hay deadline de inferencia ni cliente funcional con timeout. El timeout HTTP actual limita la lectura del cuerpo, no el tiempo total de triage. |
| Evidence literal y con número de línea correcto, comprobada por tests | Cumplido en el núcleo y con tests | `TriagePipeline`, evaluación end-to-end y tests comprueban referencias y texto original. Mantener el contrato al añadir fronteras y consumidores. |
| Máximo 3 % de fallos reales test/type/build terminan en retry | Parcial; cumplimiento no demostrado | Las métricas existen y usan causas de referencia. Falta el informe final de evaluación con numerador, denominador y errores. Un guard correcto o una predicción `flaky` no demuestran este límite. |
| CLI `ci-triage < log.txt` con JSON | Parcial respecto a la redacción literal | La CLI funcional acepta un `TriageRequest` JSON completo por stdin o archivo. Esta interpretación está documentada y aporta metadatos/historial. El modo de texto aislado no está implementado. Resolver y documentar la discrepancia sin inventar historial. |
| HTTP `POST /v1/triage` con el contrato requerido | Cumplido en código y tests simulados | Servidor local, configuración al arrancar, una instancia reutilizada y ejecución serializada. Falta prueba de entrega con modelos reales y revisión de límites operativos. |
| `make eval`: reglas sin modelo diagnóstico | Parcial como entregable final | Hay pipelines de reglas y métricas. Usan vocabulario GGUF para contar tokens, pero no inferencia generativa. Falta la tabla final y explicar esta distinción. |
| `make eval`: modelo local con prompting | Parcial como entregable final | `qwen3-base` se evalúa por la factoría común. Falta la ejecución final registrada con pesos reales. |
| `make eval`: modelo local ajustado | Parcial como entregable final | `qwen3-tuned` se evalúa por la misma factoría. Falta la ejecución final comparable con pesos reales. |
| `make eval`: referencia frontera | Pendiente | Falta componente experimental, selección de muestras, política de ejecución/caché y fila comparable. |
| Memoria del proceso ≤ 6 GB | No verificado | Se liberan modelos entre experimentos, pero eso no constituye una medición de memoria pico del servicio. |
| Latencia p95 ≤ 10 s en hardware objetivo | No verificado | Existen métricas por etapa y end-to-end, pero no una medición real aceptable de servicio/cliente con pesos y hardware objetivo. |
| Makefile correcto y actualizado | Parcial | Se actualizó el default y la invocación de pytest. `models`/`verify` apuntan a scripts inexistentes; hay ejecución duplicada de tests, definiciones repartidas de `check` y targets cuya preparación debe revisarse. |
| Datasheet actualizado | Cumplido según documentación y marca del plan humano | Existe `data/DATASHEET.md`. No se requiere recrear el dataset; comprobar enlaces y coherencia de cifras al cerrar documentación. |
| DECISIONS actualizado | Parcial | Existe `DECISIONS_AI_GEN.md`, pero `DECISIONS.md` se conservó intacto por el encargo anterior. Falta consolidar el documento oficial con resultados y recomendación final. |
| README actualizado | Parcial | Documenta la arquitectura y el servicio actual. Falta convertir la instalación con assets en un procedimiento realmente ejecutable desde un entorno limpio. |
| Quitar preprocesador de manual-labeler | Pendiente, comprobado en código | `data/manual_labeler/manual_labeler.py` mantiene `preprocessing_output`, `_preprocess_tokenizer`, panel, JavaScript y ruta `preprocess`. |
| Reproducibilidad de paquetes, herramientas y assets | Parcial | Existen `uv.lock`, manifiesto de dataset, configuración efectiva y procedencia experimental. Faltan publicación/verificación de modelos y comprobación de instalación limpia multiplataforma. |
| Tests unitarios y de integración para todo | Parcial | La última ejecución registrada pasó 177 tests Python; hay tests HTTP y de evaluación con backends simulados. Faltan adquisición de modelos, frontera, deadlines y comprobaciones reales de entrega. No interpretar «todo» como cobertura universal ya demostrada. |
| README para ejecutar el servicio en tres comandos o menos | Parcial | Hay una secuencia breve, pero asume modelos previamente adquiridos. El requisito no está cerrado desde cero. |
| Log de sesiones con IA | No verificado | La conversación existe, pero no se ha verificado un archivo de exportación completo y entregable. `IMPLEMENTATION_REPORT.md` no sustituye al log de sesión. |
| Probar funcionamiento en macOS | No verificado | No se ha realizado una prueba real en Mac durante esta tarea. Un wheel construido en Linux no basta. |
| Configurar Codex en Mac | No verificado; preparación del entorno del usuario | Requiere acceso al Mac y a la configuración local correspondiente. No es una propiedad del paquete Python. |
| SSH a la máquina de desarrollo, opcional | No verificado; opcional | No condiciona la funcionalidad ni debe abrir servicios o modificar claves automáticamente. |

### 0.2. Base ya implementada que debe conservarse

No rehacer las fases de configuración de `dev/CODEX_PLAN.md`. Ya existen:

- `ci_triage.configuration`: esquemas, loader, registro explícito y factoría única.
- Cinco TOML de producción; `positive-rules` sigue siendo el predeterminado.
- Validación sin pesos y resolución de nombres incorporados con `importlib.resources`.
- Assets simbólicos y modelos experimentales locales; rutas relativas a `MODELS_DIR`.
- CLI y HTTP construidos a partir de la misma interfaz pública.
- Evaluación end-to-end de producción y catálogos experimentales para componentes aislados.
- Exportación de `base-pipeline.toml`, `tuned-pipeline.toml` y `comparison.toml`.
- Presupuestos compartidos con SFT y equivalencia configurativa base/tuned.
- Empaquetado de los TOML en wheel/sdist y comprobación de instalación fuera del checkout.

La evidencia de tests, lint y empaquetado aquí citada pertenece a la ejecución
anterior descrita en `IMPLEMENTATION_REPORT.md`. No se han vuelto a ejecutar esos
checks para redactar este plan. Al implementarlo, obtener una nueva línea base y
conservar los resultados anteriores como historial, no como prueba de código futuro.

---

## 1. Objetivo del siguiente incremento

Pasar de una infraestructura funcional a una entrega reproducible y verificable
de la prueba técnica: recursos adquiribles, seguridad operativa, comparación de
cuatro referencias, mediciones reales y documentación final coherente.

Priorizar una PoC pequeña y mantenible. No convertir la revisión pendiente en una
reescritura general ni añadir un framework de experimentos, servicio o configuración.

Este archivo es un plan. Su creación no ejecuta ninguna fase, no publica modelos,
no envía logs a proveedores y no autoriza modificar otros archivos en el encargo
actual. Los bloques que requieren servicios externos, hardware o una ampliación de
alcance se identifican explícitamente para una futura ejecución.

## 2. Alcance y restricciones conservadas

1. Mantener el contrato `TriageRequest`/`TriageResult` y `POST /v1/triage`.
2. Mantener `positive-rules` como pipeline predeterminado.
3. Admitir exclusivamente componentes registrados en los TOML de producción.
4. Mantener inferencia de producción local; el proveedor remoto solo será una referencia experimental explícita.
5. No modificar anotaciones, TRAIN/EVAL ni pesos existentes para facilitar las pruebas.
6. No repetir entrenamiento, fusión o cuantización salvo que una tarea posterior lo requiera expresamente.
7. No seleccionar parámetros con EVAL. Ajustes de configuración y decisiones metodológicas se cierran con TRAIN.
8. No alterar prompts locales, reglas o umbrales sin una necesidad identificada y una comparación documentada sobre TRAIN.
9. No relajar el guard de retry ni convertir fallos de configuración en diagnósticos válidos.
10. No inventar resultados, métricas, hashes, horas de GPU, logs de sesión ni compatibilidad macOS.
11. Conservar los cambios existentes del usuario y no realizar commits, publicaciones o subidas como efecto secundario.
12. El cliente TypeScript quedó fuera del incremento anterior. Su implementación se identifica aquí como trabajo separado, necesario para cerrar el requisito del consumidor; no queda incluida por defecto en cambios del núcleo ni se ejecuta al redactar este documento.

El futuro trabajo de publicación completará los placeholders de modelos con datos
reales verificados. Eso es distinto de modificar hashes de un recurso ya congelado:
un archivo publicado con un hash no debe sustituirse bajo la misma identidad.

---

## FASE 1. Inspección, línea base y orden de ejecución

### 1.1. Archivos que deben inspeccionarse

```text
ENUNCIADO.md
dev/PLAN_HUMAN.md
dev/CODEX_PLAN.md
IMPLEMENTATION_REPORT.md
DECISIONS.md
DECISIONS_AI_GEN.md
README.md
docs/configuration.md
Makefile
pyproject.toml
uv.lock
src/ci_triage/configuration/
src/ci_triage/configs/assets.toml
src/ci_triage/configs/pipelines/
src/ci_triage/pipeline.py
src/ci_triage/runtime.py
src/ci_triage/api.py
src/ci_triage/cli.py
src/ci_triage/contracts.py
src/ci_triage/decision/rule_based_policy.py
src/ci_triage/diagnosis/
scripts/download_dataset.py
evaluation/
training/export_gguf.py
training/train-lora.py
data/manual_labeler/manual_labeler.py
data/manual_labeler/label_verifier.py
data/003-openrouter-label-dataset.py
data/DATASHEET.md
client/src/index.ts
client/tests/
types.ts
tests/
```

Consultar los metadatos locales de entrenamiento/exportación cuando existan, sin
leer pesos completos ni recorrer indiscriminadamente datasets o artefactos grandes.
Algunos archivos de desarrollo y datos pueden estar ignorados por Git: distinguir
presencia local de inclusión efectiva en la entrega.

### 1.2. Línea base verificable

- Registrar estado de trabajo sin descartar cambios ni exigir un árbol limpio.
- Ejecutar la suite existente y checks de formato, lint y tipos configurados.
- Separar defectos previos de regresiones. No desactivar reglas globales para obtener una salida verde.
- Identificar pruebas que ya son de integración aunque estén bajo `tests/unit/`.
- Documentar comandos que fallan por targets incompletos, dependencias o recursos ausentes.
- Confirmar qué pesos, metadatos y resultados finales existen realmente antes de generar otros.

### 1.3. Secuencia recomendada

1. Auditoría local, bugs funcionales, limpieza del etiquetador y preparación de tests.
2. Congelación local, scripts de adquisición/verificación y Makefile.
3. Deadlines y control de carga del servicio; consumidor en bloque separado.
4. Diagnosticador frontera experimental y caché reproducible.
5. Protocolo de evaluación y medición, fijado antes de EVAL.
6. Publicación de assets cuando esté preparada y exista autorización para subirlos.
7. Validación con recursos reales, evaluación final y ejecución en Mac.
8. Documentación, logs de IA y revisión de entrega.

La ausencia de un Mac, credenciales o autorización remota no impide completar
código local, fixtures, mocks, documentación y preparación de comandos verificables.

---

## FASE 2. Congelación, publicación y adquisición de modelos

### 2.1. Congelación local sin volver a entrenar

Identificar exactamente los GGUF base y tuned que se entregarán. Comprobar:

- Procedencia del mismo modelo base y de la ejecución LoRA documentada.
- Misma normalización, cuantización y disposición/precisión de tensores.
- Compatibilidad del vocabulario compartido y del prompt actual.
- Nombre, tamaño y SHA-256 calculado de cada archivo final.
- Versión o commit de llama.cpp utilizado y versiones de herramientas disponibles.
- Licencia del modelo base y obligaciones de distribución del derivado.

Si falta evidencia de algún punto, indicarlo como pendiente de recuperar; no
regenerar modelos ni atribuirles una procedencia supuesta. Reutilizar las
verificaciones existentes de `training/export_gguf.py` sin fusionar o convertir.

Preparar un inventario pequeño y legible con los dos hashes, tamaños, procedencia,
versión y notas de licencia. No incluir claves, rutas privadas innecesarias ni logs
de entrenamiento completos si basta un resumen trazable.

### 2.2. Publicación como operación separada

Preparar nombre de release, lista exacta de archivos y notas antes de solicitar
una acción de publicación. Usar `models-v1.0.0` solo si esa identidad no contiene
ya otros bytes; en caso contrario, crear otra versión y actualizar referencias de
forma explícita. No usar reemplazo forzoso de assets publicados.

Publicar únicamente cuando el usuario haya autorizado esa acción externa. Tras la
publicación, comprobar acceso a los archivos y que los hashes descargados coinciden.
No afirmar que una URL planificada existe antes de comprobarlo.

Actualizar las entradas `models.base` y `models.tuned` con URL y SHA-256 reales
coherentes con esa publicación. Mantener intacta la entrada del dataset congelado.

### 2.3. Scripts pendientes

Implementar los scripts ya previstos por Makefile:

```text
scripts/download_models.py
scripts/verify_assets.py
```

Reutilizar los contratos de `ci_triage.paths`, el manifiesto empaquetado y los
patrones de `scripts/download_dataset.py`. Extraer helpers compartidos solo cuando
reduzca duplicación concreta sin mezclar descarga con construcción de pipelines.

El downloader deberá:

1. Validar manifiesto y entradas seleccionadas antes de iniciar la descarga.
2. Rechazar placeholders, hashes mal formados y rutas que escapen del destino.
3. Descargar por streaming a un temporal en el volumen de destino.
4. Calcular SHA-256 sin cargar el GGUF completo en RAM.
5. Hacer visible el nombre final solo tras una verificación correcta.
6. Verificar y reutilizar archivos correctos ya existentes, sin descargarlos otra vez.
7. Fallar claramente ante corrupción, sin sobrescribir silenciosamente el archivo existente.
8. Limpiar temporales de descargas fallidas y permitir reintentar de manera segura.
9. Funcionar con rutas que contengan espacios y desde fuera del checkout.

El verificador deberá comprobar recursos locales sin red ni modificaciones,
señalar exactamente qué falta o no coincide y devolver código distinto de cero.
Distinguir el hash del archivo comprimido del dataset de la integridad de sus
archivos extraídos; no afirmar que lo segundo queda verificado solo por lo primero.

La factoría continuará sin descargar ni recalcular hashes por petición HTTP.
Documentar cuándo se verifica la adquisición y qué garantías corresponden a esa
verificación, a la presencia local y a la carga del modelo.

### 2.4. Tests de adquisición

Usar archivos diminutos y transportes simulados o un servidor local. Cubrir descarga
correcta, reutilización, checksum incorrecto, truncamiento, error de red, manifiesto
inválido, recursos ausentes y conservación de archivos existentes. Las pruebas
normales no accederán a GitHub ni descargarán pesos reales.

**Aceptación:** una instalación limpia puede adquirir y verificar ambos modelos;
repetir el comando es seguro y un archivo corrupto nunca se acepta como válido.

---

## FASE 3. Seguridad operativa: deadlines, fallbacks y recursos

### 3.1. Separar las garantías

Definir y comprobar por separado:

- Timeout de conexión y lectura de la petición.
- Espera para acceder al pipeline compartido.
- Duración de compresión, tokenización e inferencia.
- Deadline total observado por el consumidor.
- Liberación o recuperación de trabajo que ha superado ese deadline.

Un timeout de socket o `Future.result(timeout=...)` no demuestra que la inferencia
haya terminado. Cancelar un future no detiene un backend nativo que ya se ejecuta.

### 3.2. Servicio local

Inspeccionar la solución actual de `ThreadingHTTPServer`, el lock del pipeline y
el lock interno de `LlamaCppDiagnoser`. Mantener una sola instancia de pesos por
worker y evitar acceso concurrente inseguro al vocabulario o a la inferencia.

Introducir la solución mínima que permita:

1. Limitar peticiones en espera y el tiempo de admisión.
2. Evitar crecimiento ilimitado de threads, colas o cuerpos de petición en memoria.
3. Responder de manera determinista a saturación y deadline agotado.
4. Mantener una ruta de fallback válida para el consumidor.
5. Evitar que el resultado tardío de una petición se reutilice para otra.
6. Recuperar o cerrar el servicio de forma acotada tras un backend bloqueado.

Preferir cancelación soportada por el backend si realmente puede garantizarse y
probarse. Si hace falta un proceso de inferencia gestionado, justificarlo con la
necesidad de recuperación y medir su memoria e inicialización. No lanzar un modelo
nuevo por petición ni multiplicar workers como solución automática.

Fijar límites de tamaño y tiempos documentados compatibles con logs de varios MB.
No truncar silenciosamente logs ni cambiar números de línea. Mantener errores de
entrada y arranque separados de los fallbacks de ejecución.

### 3.3. Consumidor y exclusión anterior de TypeScript

El requisito «el cliente devuelve escalate y no bloquea» no queda cerrado solo con
el servidor. `client/src/index.ts` sigue siendo un esqueleto.

Mantener la implementación del cliente como **bloque separado de alcance**. Si se
encarga posteriormente, implementar `CiTriagePort` con contrato validado, deadline
total, cancelación de la petición y fallback ante timeout, conexión fallida, HTTP
inválido, JSON inválido, respuesta incompatible o evidencia no literal.

El resultado de fallback deberá ser un `TriageResult` válido, con `unknown`,
`escalate`, evidencia vacía, latencia real y una identificación explícita del
fallback; no fingir que respondió un modelo que no llegó a ejecutarse.

No reintentar llamadas automáticamente de forma ilimitada ni confundir retry de
transporte con la acción de negocio `retry`. Mantener `previousAttempts` y no
inventar historial. Hasta completar este bloque o disponer de otro consumidor
equivalente verificado, marcar el requisito del cliente como pendiente.

### 3.4. Tests de seguridad

Cubrir backend que lanza error, backend lento, backend bloqueado, cola saturada,
peticiones simultáneas, lectura parcial, cierre durante trabajo y recuperación.
Utilizar sincronización controlada y plazos cortos; no tests que esperen diez
segundos repetidamente o dependan de tiempos de inferencia reales.

Conservar los tests de retry con historial vacío explícito, mismo SHA y otros SHA;
añadir historial intercalado y varios intentos sin relajar la política actual.
Cubrir evidence con Unicode, CRLF, líneas vacías y referencias descartadas.

**Aceptación:** las garantías de servidor y consumidor se prueban por separado;
ninguna petición puede provocar acumulación ilimitada o un bloqueo indefinido del
llamador. No declarar este bloque completo por añadir únicamente un timeout de red.

---

## FASE 4. Referencia frontera solo para evaluación

### 4.1. Ubicación y límites

Implementar el diagnosticador remoto dentro de `evaluation`, por ejemplo en
`evaluation/frontier.py`, adaptando el nombre a las convenciones del repositorio.
Reutilizar el contrato diagnóstico y la infraestructura de errores y métricas.

No añadirlo al registro ni al catálogo de producción. `positive-rules`,
`qwen3-base` y `qwen3-tuned` no deben efectuar peticiones externas, ni siquiera
como fallback. No introducir una dependencia de red al importar el núcleo.

Inspeccionar la infraestructura de etiquetado remoto existente para aprovechar
autenticación y transporte cuando encajen. No reutilizar anotaciones del profesor
como si fueran predicciones nuevas ni enviar causas/evidencias de referencia.

### 4.2. Configuración experimental

Registrar explícitamente proveedor, identificador/versionado del modelo, prompt,
parámetros de generación, timeout, número máximo de intentos, política de truncado
si fuera imprescindible y límite de gasto. Credenciales solo desde el entorno;
no guardarlas en TOML, cachés ni resultados.

No elegir un modelo concreto por su nombre recordado. En la futura implementación,
confirmar disponibilidad, interfaz y precios si se usarán para estimar gasto.
La ejecución real requiere selección y presupuesto definidos y autorización para
enviar las muestras; la preparación local y los tests usan mocks.

### 4.3. Comparación justa

- Fijar selección de IDs, split y semilla antes de consultar resultados.
- Si se usa una muestra, ejecutar las cuatro configuraciones sobre esos mismos IDs para la tabla comparable.
- Separar resultados locales sobre todo EVAL de resultados sobre la muestra frontera.
- Definir si la referencia recibe el mismo contexto comprimido o el log completo.
- Si recibe el log completo, etiquetarla como referencia con otro contexto; no atribuir toda diferencia al modelo.
- Documentar relación entre el modelo profesor y el modelo frontera y posibles errores correlacionados.
- Informar el subconjunto revisado por humanos y no presentar acuerdo con el profesor como verdad independiente.
- Usar una política de decisión común cuando se comparen pipelines de diagnóstico y decisión.
- No dar por calibrada una confianza remota ni hacerla comparable con `confidence=1.0` local sin explicación.

### 4.4. Respuestas, caché y errores

Validar salida estructurada, causas, límites y referencias de evidencia. Las
referencias deben existir en el texto enviado y remontarse al log original.
Las respuestas inválidas, timeouts y límites de cuota se registran como errores
experimentales; no como aciertos `unknown` ni como datos omitidos silenciosamente.

Guardar una caché de respuestas identificada por hash del input, modelo/revisión,
prompt y parámetros. Cambiar cualquiera de ellos invalida la reutilización. La
caché permite regenerar métricas y tablas sin repetir llamadas pagadas. Registrar
si una respuesta procede de red o caché y separar latencia de reproducción de
latencia de la llamada original.

No reutilizar respuestas del etiquetado como caché de este experimento sin un
protocolo explícito que explique la falta de independencia. No incluir secretos
ni payloads privados innecesarios en los artefactos compartidos.

**Aceptación:** el experimento frontera funciona con mocks y reproducción offline;
la producción permanece local y una ejecución remota real solo ocurre de forma explícita.

---

## FASE 5. Completar la evaluación y la tabla del enunciado

### 5.1. Reutilizar la infraestructura

Extender `evaluation/config.py`, `runner.py` y `metrics.py` solo cuando lo exijan
las métricas nuevas. Mantener la factoría común para producción, etapas aisladas,
smoke tests, hashes, semillas, selección e historial explícito.

No crear otro evaluador que vuelva a construir manualmente los pipelines locales.
Mantener carga y liberación secuencial de modelos.

### 5.2. Tabla principal

Preparar un formato legible, además de JSON/CSV, con estas cuatro configuraciones:

1. Reglas sin inferencia generativa, usando la definición de producción acordada.
2. Qwen3 base con prompting.
3. Qwen3 ajustado.
4. Modelo frontera experimental.

Incluir como mínimo:

| Campo | Interpretación |
|---|---|
| Configuración, versión y hash | Identidad del sistema realmente ejecutado |
| Split, selección e historial | Población y escenario de la comparación |
| Intentadas, válidas y errores | Cobertura y fallos visibles |
| Accuracy y macro-F1 | Calidad diagnóstica, con etiquetas incluidas documentadas |
| Evidencia | Exactitud de referencias y conservación de evidencia anotada |
| Retry sobre fallos reales | Numerador, denominador, tasa y estado del límite del 3 % |
| Escalados y needs-human | Distribución de acciones |
| Coste por 100 fallos | Intervalo y escenario explícito para local-fix |
| p95 y alcance de medición | No mezclar etapa, servicio y cliente |
| RAM pico, cuando se haya medido | Valor, unidad, proceso y hardware |
| Reducción de tokens | Solo con el tokenizador y contexto correspondientes |

No sustituir datos ausentes por ceros. Una fila pendiente o reproducida desde
caché debe indicarlo y no equivale a una comparación completa.

`make eval` debe ofrecer el recorrido documentado de la tabla sin activar gastos
remotos por sorpresa. Mantener TRAIN por defecto. Diseñar una opción explícita para
incluir frontera desde caché o desde red, con errores claros si faltan los datos.
No presentar una tabla de tres filas como cumplimiento del requisito de cuatro.

### 5.3. Restricción del 3 %

Calcular:

```text
retry_inseguro = casos cuya causa de referencia es test/type/build y acción predicha es retry
fallos_reales = casos con causa de referencia test/type/build
tasa = retry_inseguro / fallos_reales
```

Explicitar la población válida y reportar también fallos reales intentados y
errores. Con denominador cero, falta de muestras o errores que impidan evaluar el
conjunto, el estado no es «cumplido»: debe ser indefinido o incompleto.

Informar resultado empírico y tamaño de muestra. Si se incorpora un intervalo de
incertidumbre, distinguirlo del criterio empírico del enunciado: cero errores en
pocos ejemplos no demuestra una garantía universal menor del 3 %.

No evaluar el denominador con causas predichas ni mezclar violaciones del historial
con errores diagnósticos: son métricas distintas.

### 5.4. Coste y resolución

Conservar los costes del enunciado y la distinción existente entre etiqueta de
acción y éxito observado. `local_fix_success_rate` sigue siendo una hipótesis
explícita cuando no se ejecutan reparaciones.

Documentar el incentivo anómalo de un local-fix fallido más barato que escalar,
sin alterar unilateralmente la función oficial ni relajar seguridad para reducir coste.
Separar gasto real de la API frontera del modelo económico de acciones de triage.

### 5.5. Ejecución final

Primero comprobar el recorrido en muestras de TRAIN. Fijar configuraciones,
criterios de selección, límites y protocolo de medición. Después ejecutar la
evaluación final EVAL sin ajustar parámetros a sus resultados.

Conservar IDs, hashes y resultados brutos. Una repetición por bug o cambio de
código debe quedar identificada; no sobrescribir la ejecución anterior ni elegir
la repetición con mejores resultados sin explicarlo.

**Aceptación:** tabla regenerable desde artefactos, con las cuatro referencias
comparables y conclusiones respaldadas por métricas, no por tests simulados.

---

## FASE 6. Medición real de latencia y memoria

### 6.1. Protocolo previo

Crear un procedimiento de benchmark separado del scoring pesado para medir el
proceso que se pretende desplegar. Registrar:

- CPU, núcleos/hilos, RAM, arquitectura y sistema operativo.
- Versiones de Python, llama-cpp-python y backend relevante.
- Modelo y hash, contexto, compresión, generación, threads y capas GPU.
- Selección de logs y distribución de tamaños.
- Calentamiento, repeticiones, concurrencia y orden de ejecución.
- Alcance temporal: inicialización, llamada al pipeline, HTTP y consumidor.

Medir el camino CPU requerido en Linux sin GPU. En Apple Silicon registrar de
forma explícita si se usa CPU o Metal; no presentar ambos como la misma condición.
No reclamar soporte Mac a partir de un benchmark Linux.

### 6.2. Memoria

Medir memoria residente/pico durante carga y ejecución, no solo memoria Python
trazada. Incluir tokenizador, backend y workers necesarios para servir; explicar
si se suma un árbol de procesos y cómo se tratan páginas compartidas.

Mostrar bytes y conversión a GB/GiB; no tratar 6 GB y 6 GiB como límites idénticos.
Separar memoria del evaluador de memoria del servicio. Documentar diferencias de
medición entre Linux y macOS y evitar comparar unidades o métodos incompatibles.

### 6.3. Latencia

Reportar p50, p95 y máximo, junto a la población usada. Separar arranque en frío
de peticiones con modelo cargado. La prueba del requisito debe identificar cuál
de esos alcances corresponde a la experiencia del llamador.

Incluir tiempos y tasas de fallbacks, saturaciones y timeouts. No reducir
artificialmente el p95 calculándolo solo sobre peticiones rápidas exitosas. La
latencia de caché frontera no mide latencia del modelo remoto.

### 6.4. Si no se cumplen los límites

Publicar el incumplimiento y localizar el cuello de botella antes de optimizar.
Hacer cambios mínimos y medidos con TRAIN. Mantener comparabilidad base/tuned y
no introducir un cambio de pesos, prompt o compresor bajo la misma identidad.

Los tests sintéticos prueban comportamiento de límites; el benchmark real prueba
rendimiento. Ninguno sustituye al otro.

**Aceptación:** resultados medidos en hardware identificado, con estado explícito
de los límites de 6 GB y 10 s; si fallan, se informa sin declarar el objetivo cumplido.

---

## FASE 7. Retirar el preprocesador del etiquetador manual

Limitar esta fase a `data/manual_labeler` y sus tests/documentación asociada.

Eliminar:

- Estado `_preprocess_tokenizer`.
- Método `preprocessing_output` y dependencias usadas exclusivamente por él.
- Ruta `preprocess`.
- Panel «Salida del preprocesador».
- JavaScript de carga, caché y reseteo de ese panel.

Preservar visor del log original, búsqueda, paginación, apertura del archivo,
selección de evidencias, validación, guardado y revisión de anotaciones. No retirar
los compresores del núcleo ni cambiar la normalización de inferencia.

Probar con una copia sintética del dataset. Verificar que no se carga un tokenizador
ni un modelo al abrir el etiquetador y que las evidencias siguen usando el log
original. No abrir el dataset congelado en modo escritura para hacer pruebas.

**Aceptación:** no queda interfaz ni endpoint que ejecute el preprocesador y la
edición manual sobre una muestra de prueba conserva su comportamiento.

---

## FASE 8. Auditoría de código, tests y Makefile

### 8.1. Revisión orientada a riesgos

Revisar de forma sistemática los módulos productivos, evaluación, scripts de
adquisición/exportación y herramientas de anotación. Clasificar hallazgos por
impacto y corregir primero:

1. Seguridad de acciones y literalidad de evidencia.
2. Bloqueos, carreras, recursos sin liberar y consumo no acotado.
3. Validación, errores y recuperación ante archivos corruptos.
4. Contaminación de evaluación, selección o métricas.
5. Rutas, instalación, dependencias y comportamiento multiplataforma.
6. Problemas de lint/formato y documentación que oculten o dificulten lo anterior.

Para cada bug funcional, añadir una prueba que reproduzca el problema antes de
corregirlo. No reinterpretar todos los TODO como requisitos nuevos. No aplicar
refactorizaciones masivas o supresiones de lint para cerrar el contador.

### 8.2. Organización de tests

Mantener una suite rápida sin Internet, GPU, modelos ni dataset completo.
Distinguir explícitamente integración simulada de integración con recursos reales.

Incorporar cobertura de:

- Descarga/verificación y manifest inválido.
- Frontera con mocks, respuestas inválidas, cuota, timeout y caché.
- Deadline, cola, saturación y recuperación del servicio.
- Cliente, únicamente en el bloque separado correspondiente.
- Equivalencia y seguridad ya cubiertas por tests actuales.
- Etiquetador sin preprocesador.
- Paquete instalado y ejecución fuera del checkout.
- Smoke real de cada pipeline con archivos previamente verificados.

Las pruebas con modelos reales requieren opt-in y recursos locales; nunca deben
descargarlos implícitamente. Si faltan, informar omitidas o no ejecutadas, no exitosas.

### 8.3. Makefile

Revisar `setup`, `deps`, `data`, `models`, `verify`, `serve`, `eval`, `test`,
`test-unit`, `test-integration`, `test-coverage`, `check`, `lint` y `format-check`.

- Hacer que todos los targets documentados apunten a comandos existentes.
- Instalar el extra de inferencia en el recorrido que promete ejecutar los pipelines actuales.
- Separar dependencias de servicio, desarrollo/evaluación y entrenamiento.
- Evitar que levantar el servicio requiera instalar herramientas de entrenamiento o cliente innecesarias.
- Ejecutar cada suite una sola vez; consolidar la definición repartida de `check`.
- Asegurar directorios/markers y dependencias necesarios para integración y cobertura.
- Mantener TRAIN por defecto y exigir opt-in para llamadas frontera.
- Propagar códigos de salida y citar rutas correctamente.
- No ejecutar entrenamiento, publicación ni inferencia masiva desde `setup` o `test`.

**Aceptación:** todos los targets anunciados funcionan en el entorno documentado
o explican un requisito real; ningún comando «verde» oculta pruebas que no se ejecutaron.

---

## FASE 9. Reproducibilidad e instalación limpia

Conservar `uv` y `uv_build`. No cambiar backend o gestor de dependencias por
preferencia. Mantener el lockfile coherente y comprobar instalación con las
versiones realmente resueltas.

Documentar versiones necesarias de Python, Node si se usa el cliente, herramientas
de compilación y backend llama.cpp. No depender del entorno Conda, symlinks o rutas
absolutas del equipo de desarrollo para instalar el paquete en otra máquina.

Separar estos recorridos:

1. Ejecutar el servicio con GGUF congelados.
2. Ejecutar tests/smoke y evaluación.
3. Reproducir entrenamiento/exportación, sin exigirlo para inferencia.

Comprobar el wheel/sdist instalado en un entorno limpio, lectura de TOML desde otro
directorio, ejecución de los entrypoints y resolución mediante variables de entorno.
Verificar adquisición una vez y reutilización offline posterior.

Conservar procedencia de modelo base, adaptador, hashes GGUF y configuración
efectiva. Las rutas absolutas generadas para exportaciones experimentales deben
documentarse como locales; las configuraciones de producción deben ser portables.

**Aceptación:** otra instalación puede obtener los mismos recursos y ejecutar el
servicio sin copiar el entorno virtual del desarrollador ni volver a entrenar.

---

## FASE 10. Documentación final y logs de IA

### 10.1. DECISIONS.md

Usar `DECISIONS.md` y `DECISIONS_AI_GEN.md` para consolidar el documento oficial en
la futura tarea de documentación. No sustituir automáticamente decisiones humanas
por el texto generado sin comprobarlas.

Incluir decisiones, alternativas, relación causa/acción, tratamiento de historial,
fallbacks, presupuestos, independencia de evaluación, costes, resultados reales,
limitaciones y recomendación de producción con condiciones concretas.

Añadir el registro de aproximadamente 0,08657 horas de entrenamiento GPU observado,
hardware y alcance de la medición. Si hubo más intentos no registrados, indicarlo
sin inventar un total. No presentar minutos de entrenamiento como tiempo de toda
la preparación, exportación o investigación.

### 10.2. README y contrato de la CLI

Ofrecer como máximo tres comandos para instalar lo necesario, adquirir/verificar
assets y arrancar el servicio. Probarlos desde un entorno limpio. Declarar
prerrequisitos de sistema sin esconder trabajo manual esencial para obtener modelos.

Resolver explícitamente la discrepancia de `ci-triage < log.txt`:

- Preservar como interfaz principal el JSON completo ya acordado.
- Explicar qué metadatos e historial necesita el sistema y por qué texto aislado no los aporta.
- Si se encarga compatibilidad adicional, diseñar un modo explícito de log con metadatos/historial proporcionados; no interpretar ausencia de historial como primer triage conocido.
- Si se mantiene solo JSON, registrarlo como desviación interpretativa del enunciado, no como soporte literal de texto plano.

Documentar servicio, selección de pipelines, evaluación con cuatro referencias,
tests, limitaciones, versiones, assets, hardware y coste de llamadas remotas.
Mantener el datasheet sin reescribir hechos o cifras por cambios de código.

### 10.3. Log de sesiones con IA

Inventariar las exportaciones o logs originales disponibles. Conservar una copia
auténtica y un índice que relacione sesiones con cambios y fechas. No reconstruir
conversaciones ausentes ni presentar este plan como log de sesión.

Antes de preparar una copia para entrega, revisar credenciales y datos privados;
si se redacta contenido sensible, identificar la redacción y conservar trazabilidad
sin publicar el secreto. No intentar exportar razonamiento privado del asistente.

**Aceptación:** documentación coherente con comandos y resultados; logs de IA
entregables o una limitación explícita de qué sesiones no pudieron recuperarse.

---

## FASE 11. Validación en macOS y entorno de trabajo

### 11.1. Prueba real en Mac

Ejecutar en un Mac Apple Silicon de referencia, cuando esté disponible:

1. Instalación limpia según README.
2. Descarga y verificación de dataset/modelos.
3. Suite rápida, lint y comprobaciones de tipos aplicables.
4. Smoke de reglas, Qwen base y Qwen tuned con recursos reales.
5. CLI, HTTP, reutilización, fallbacks y cierre.
6. Benchmark bajo el protocolo fijado.
7. Lectura de recursos desde fuera del checkout y rutas con espacios.

Registrar macOS, chip, RAM, arquitectura del intérprete y backend utilizado. No
confundir ejecución bajo Rosetta con ARM nativo. Resolver incompatibilidades sin
alterar configuraciones comparadas silenciosamente.

Si no hay acceso a ese equipo, preparar los pasos y mantener «no ejecutado en Mac».
La preparación de instrucciones o CI simulado no equivale a la prueba real.

### 11.2. Configuración de Codex en Mac

Tratarlo como preparación del entorno del usuario, separada del paquete. Consultar
las instrucciones oficiales vigentes al ejecutarlo; no fijar aquí comandos o
versiones que puedan quedar obsoletos.

Verificar apertura del repositorio, permisos necesarios y ejecución de tests sin
copiar tokens, credenciales o configuraciones privadas del equipo anterior. No
modificar ajustes de seguridad o servicios del sistema como efecto secundario.

### 11.3. SSH opcional

Mantener fuera del camino crítico. Si se solicita, preparar acceso mediante claves
y verificación de host; no abrir puertos, publicar credenciales ni modificar
`authorized_keys` sin el encargo correspondiente. No condiciona la entrega de ci-triage.

---

## 3. Criterios de aceptación consolidados

Actualizar el estado de cada objetivo con evidencia durante la futura ejecución:

- [ ] Revalidada la base existente sin rehacer la arquitectura declarativa.
- [ ] Modelos finales identificados con procedencia, tamaños, licencia y hashes reales.
- [ ] Publicación autorizada y comprobada, o bloqueo de publicación explícitamente registrado.
- [ ] Descarga/verificación idempotentes, probadas y conectadas a Makefile.
- [ ] Guard de retry y literalidad de evidence preservados y comprobados.
- [ ] Deadlines, límites de carga y recuperación del servicio implementados y probados.
- [ ] Requisito del consumidor cerrado en su bloque separado, o marcado pendiente sin atribuirlo al servidor.
- [ ] Frontera experimental aislada de producción, con selección, presupuesto, validación y caché.
- [ ] Tabla de cuatro referencias reproducible sobre poblaciones comparables.
- [ ] Tasa de retry sobre fallos reales calculada con denominador y estado de cumplimiento honesto.
- [ ] p95 y memoria medidos en hardware identificado, sin confundir tests con benchmarks.
- [ ] Preprocesador retirado del etiquetador sin modificar datos congelados.
- [ ] Auditoría funcional y targets de Makefile completados sin ocultar errores.
- [ ] Instalación limpia y recursos empaquetados verificados.
- [ ] README de tres comandos comprobado y discrepancia de CLI documentada.
- [ ] DECISIONS oficial consolidado con resultados, horas de GPU y recomendación.
- [ ] Logs auténticos de IA preparados para entrega o ausencias documentadas.
- [ ] Prueba real macOS realizada, o identificada expresamente como no ejecutada.
- [ ] Configuración de Codex en Mac verificada si se dispone de acceso y se encarga.
- [ ] SSH tratado como opcional, sin impedir el cierre de los objetivos principales.

Un objetivo condicionado a hardware, servicio externo o ampliación de alcance no
se marca cumplido por haber escrito instrucciones. Diferenciar «implementado»,
«probado con mocks», «probado con recursos reales» y «medido en hardware objetivo».

## 4. Entregable de la futura implementación

Proporcionar un informe que incluya:

1. Matriz inicial y final de objetivos, con evidencia por cada estado.
2. Archivos creados/modificados y decisiones de compatibilidad.
3. Bugs corregidos y tests que los reproducen.
4. Inventario/versiones/hashes de recursos y estado real de publicación.
5. Comandos de instalación, servicio, evaluación y reproducción offline.
6. Resultados de tests, lint, tipos y pruebas reales, incluidas omisiones.
7. Tabla final, métricas de seguridad, latencia, memoria y límites de interpretación.
8. Coste de llamadas externas y alcance del registro de horas GPU.
9. Estado del consumidor, macOS, logs de IA y preparación de Codex.
10. Diferencias justificadas respecto a este plan y trabajo pendiente.

No presentar el objetivo global como completo mientras queden requisitos empíricos
sin medir o componentes explícitamente excluidos necesarios para cumplirlo.
Priorizar evidencia verificable y una entrega funcional sobre añadir complejidad.
