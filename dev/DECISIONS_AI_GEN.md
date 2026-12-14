# 1. Introducción

Versión actualizada y sintetizada de `DECISIONS.md`, que se conserva intacto.
Describe el comportamiento implementado y separa las hipótesis de los resultados
que todavía requieren medición.

La pregunta principal es si un modelo local ajustado puede reducir el trabajo del
modelo frontera sin esconder fallos reales de CI. Las preguntas complementarias son:

- Si el dataset representa suficientes mecanismos de fallo con etiquetas fiables.
- Cuánto contexto se puede eliminar sin perder evidencia diagnóstica.
- Qué aportan las reglas, el modelo base y el modelo ajustado, respectivamente.
- Qué configuración reduce el coste respetando seguridad, memoria y latencia.

La información diagnóstica explica por qué ha fallado CI. La información resolutiva
permite corregir el problema y puede requerir código fuente y contexto adicional.
Esta prueba de concepto evalúa diagnóstico y decisión; conservar evidencia no
demuestra que un agente pueda reparar el código con el resumen.

# 2. Trabajos relacionados y alternativas

Se utiliza Qwen3-1.7B generativo, ajuste supervisado LoRA y ejecución local mediante
llama.cpp/GGUF. Un generador permite producir causa, evidencia, explicación y acción
propuesta; una cabeza discriminativa o dos cabezas causa/acción son alternativas
experimentales pendientes.

Se consideró usar herramientas de reducción de logs como RTK. Su reescritura y
agrupación complicarían recuperar las líneas originales, por lo que se conserva
selección explícita de líneas con Python. No se añaden segmentación avanzada,
procesamiento incremental ni un framework de configuración.

Hydra, OmegaConf, descubrimiento de plugins e inyección de dependencias mediante
framework aportarían complejidad innecesaria aquí. Se utilizan TOML, Pydantic,
registros explícitos y composición de objetos.

# 3. Metodología

Las hipótesis siguen siendo que parte del triage puede resolverse sin un agente,
que la compresión conserva información suficiente y que el ajuste aporta valor
frente a reglas y prompting. Ninguna de ellas queda demostrada por una
refactorización de configuración o por tests con modelos simulados.

## 3.1 Adquisición de datos

Según `data/DATASHEET.md`, el dataset congelado contiene 386 logs de 10 repositorios,
128 anotaciones revisadas manualmente y 324 familias diagnósticas estimadas. TRAIN
contiene 289 muestras y EVAL 97. Incluye TypeScript/JavaScript, Python y Rust, entre
otros ecosistemas. Estas cifras proceden de la documentación existente; esta tarea
no ha vuelto a adquirir, anotar ni dividir datos.

El muestreo utiliza como máximo un job por run. La adquisición dirigida refuerza
clases escasas como lint y flaky. La curación limita a dos muestras por familia,
estimada mediante similitud de Jaccard de rootCause y evidencia, con revisión
humana. La estratificación considera causa, acción, su combinación, repositorio
y revisión humana. Los logs originales y la trazabilidad se conservan.

El profesor remoto y el anotador humano trabajan con los logs originales y los
mismos criterios. Los logs de más de 1 MB se omiten en el etiquetado remoto, sin
truncarlos, y pueden revisarse manualmente. El éxito de una ejecución posterior
con el mismo código no demuestra por sí solo un fallo flaky; un timeout tampoco.
Ante evidencia insuficiente se utiliza `unknown`.

La acción de referencia no tiene la misma interpretación que la causa: `retry`
y `escalate` pueden ser decisiones razonables para un mismo fallo recuperable.
La etiqueta no demuestra resolución ni autoriza ejecutar una corrección.
La distribución real de fallos de la empresa es desconocida, por lo que no se
presupone representatividad empresarial.

## 3.2 Compresión de contexto

Los compresores preservan la relación con las líneas originales. El pipeline
devuelve texto literal del log para las evidencias, aunque la selección utilice
texto normalizado. Las reglas diagnósticas y las de compresión son independientes.

- `identity` conserva el log sin comprimir, incluso por encima del presupuesto.
- `head-tail` selecciona cabecera y final con comprobaciones del conteo real.
- `positive-rules` selecciona bloques relevantes, elimina redundancia y utiliza
  head/tail como fallback cuando corresponde.

No se cambian algoritmos, expresiones regulares ni prompts en esta tarea.
`compression_max_tokens` expresa la petición del usuario, no la capacidad total
del contexto. Qwen reserva instrucciones, plantilla y respuesta mediante el helper
compartido con SFT. El diagnoser conserva la comprobación final del contexto.
Un contador de bytes solo se usa como control experimental; no estima tokens LLM.

## 3.3 Diagnóstico

El diagnóstico determinista utiliza la evidencia más fuerte por causa y se abstiene
ante conflictos; repetir líneas no aumenta artificialmente su puntuación.

El modelo local genera JSON restringido por una gramática: causa, líneas de
evidencia, raíz del problema y acción propuesta. Las referencias deben pertenecer
al contexto recibido. `confidence=1.0` sigue siendo una constante de la PoC,
también para sus fallbacks `unknown`, y no una probabilidad calibrada.

El entrenamiento existente usa tres épocas sobre TRAIN, sin early stopping ni
selección con EVAL. El prompt y padding no contribuyen a la pérdida; se supervisa
la respuesta JSON y EOS. PyTorch, Transformers y PEFT sirven para entrenamiento;
la inferencia GGUF no necesita cargarlos. El tokenizador Hugging Face permanece
disponible como componente opcional de configuración, con acceso solo local.

La exportación conserva la normalización del modelo base y ajustado desde el
mismo checkpoint, la fusión LoRA, la comparación de disposición y precisión de
tensores y la cuantización equivalente. `--keep-intermediates` conserva los HF y
F16; de lo contrario se eliminan tras una exportación correcta. No se ha ejecutado
entrenamiento ni regenerado pesos durante esta tarea.

## 3.4 Decisión y seguridad

La política autoriza acciones; la propuesta generada por el modelo no la sustituye.
Se conserva exactamente la lógica actual y sus umbrales por defecto:

| Condición | Acción |
|---|---|
| Confianza menor de 0.8 o sin evidencia | `escalate` |
| Flaky, confianza ≥ 0.95, explicación y ningún retry previo para el SHA | `retry` |
| Lint, confianza ≥ 0.8 y evidencia | `local-fix` |
| Resto | `escalate` |

La política actual es más conservadora que prohibir dos retries consecutivos:
impide otro retry si aparece cualquier retry previo para el mismo SHA en el
historial recibido. `previousAttempts` es obligatorio; un array vacío representa
un historial conocido sin intentos. No se infiere de reintentos retrospectivos
de GitHub. Evaluación exige historial proporcionado o un escenario explícito
de primer triage.

La taxonomía de anotación admite, bajo evidencia suficiente, retry en infra y
needs-human. La política implementada no los emite automáticamente. No se amplía
su comportamiento durante esta refactorización.

`local-fix` sigue siendo una recomendación abstracta: no hay catálogo de operaciones
mecánicas ni comprobación de capacidades del consumidor. Identificar lint no
demuestra que exista una corrección segura. El servicio no ejecuta acciones.
Esta limitación ya existía y no se oculta añadiendo capacidades ficticias al contrato.

La restricción de retry ≤ 3 % sobre fallos reales se evalúa con causas verificadas
`test/type/build`, no con las predicciones. Preservar el guard del historial y los
umbrales no demuestra que esa tasa se cumpla sobre datos reales.

## 3.5 Integración y configuración

CLI y HTTP no tenían implementación previa. Ahora reciben el mismo `TriageRequest`
JSON y utilizan `load_pipeline()`. La CLI acepta archivo o stdin; el enunciado
mostraba texto aislado, pero eso no aporta los metadatos ni el historial necesarios.
Se mantiene la interpretación ya indicada en `DECISIONS.md`: JSON completo.
El cliente TypeScript queda fuera del alcance, por decisión expresa del usuario.

El pipeline por defecto es `positive-rules`. Se incorporan también `identity-rules`,
`head-tail-rules`, `qwen3-base` y `qwen3-tuned`. Los Qwen solo difieren en nombre,
identificación de modelo y pesos; los tres de reglas, en nombre y compresor.
Los umbrales coinciden con la política y los experimentos previos.

La separación de responsabilidades es:

```text
assets.toml           → inventario de recursos
Pipeline TOML        → componentes y argumentos
Evaluation TOML      → experimentos y escenarios
Training arguments   → entrenamiento y exportación
```

`configuration/schemas.py` valida estructura y argumentos sin instanciar objetos.
El registro relaciona identificadores estables con clases internas mediante mapas
inmutables por categoría. El loader distingue nombres incorporados y rutas
explícitas. La factoría resuelve recursos, comprueba archivos y compone el pipeline.
No se aceptan factorías Python arbitrarias en los nuevos TOML.

Las configuraciones incorporadas se leen con `importlib.resources` y viajan en
wheel y sdist usando el backend existente `uv_build`. No dependen del checkout.
Las rutas de modelos relativas siguen siendo relativas a `MODELS_DIR`; las rutas
de pipelines en una suite son relativas al archivo de experimento. No hay herencia,
interpolación implícita de variables ni búsqueda automática de plugins.

Los assets GGUF se resuelven como `MODELS_DIR/revision/filename`. Los modelos de una
exportación nueva usan `model_name` explícito, sin confundirse con los congelados.
El manifiesto conserva los placeholders de URL y SHA-256: las releases y scripts
de adquisición de modelos siguen pendientes. Se asumen copias locales verificadas;
no se descargan ni se recalculan hashes en cada petición.

HTTP usa `ThreadingHTTPServer` de la biblioteca estándar para evitar dependencias
nuevas en esta PoC local. Construye el pipeline antes de escuchar y lo comparte
con un lock que cubre todo el proceso, incluida la tokenización. El lock existente
del diagnoser solo cubría la inferencia. Al cerrar se esperan peticiones y se
liberan los handles del backend. No hay administración ni recarga dinámica.

Un error de configuración impide arrancar. Un error durante una petición válida
produce `unknown/escalate` con evidencia vacía. La biblioteca y evaluación siguen
propagando o registrando los errores de ejecución. No hay cancelación forzosa de
inferencia al llegar a 10 s; el cliente sigue siendo responsable del timeout y
fallback del contrato. No se afirma cumplimiento de rendimiento sin medirlo.

### Tests

Las pruebas nuevas usan archivos ficticios y backends simulados. Cubren esquemas,
registro, rutas, assets, argumentos, presupuesto compartido, limpieza de recursos,
equivalencia de TOML, serialización JSON, guard de retry, CLI, HTTP concurrente y
evaluación con la factoría común. Los smoke tests existentes conservan conteo de
bytes y `EscalatePolicy`. No requieren GPU, Internet, entrenamiento ni dataset real.
Se comprueba además la instalación del wheel fuera del repositorio.

## 3.6 Evaluación

Se conservan cuatro etapas: compresión, diagnóstico, decisión y end-to-end.
Los catálogos experimentales anteriores permiten composición y controles aislados;
solo deben cargarse archivos de confianza, pues ese formato admite referencias
Python. Las definiciones de producción pasan por la factoría común y únicamente
aceptan componentes registrados.

Las suites nuevas pueden referenciar nombres o TOML externos. `rules.toml` pasa a
usar el tokenizador GGUF base y tres pipelines de producción: son 15 experimentos.
`smoke.toml` mantiene 14. Se añade una suite de producción con los tres pipelines
principales para ejecutar exclusivamente end-to-end. El split sigue siendo un
argumento explícito del evaluador, con TRAIN por defecto en Makefile.

`comparison.toml` exportado referencia dos archivos de pipeline y mantiene sus
catálogos para evaluar etapas aisladas. Los nuevos TOML apuntan a los GGUF realmente
exportados. Se acepta el antiguo argumento `--compressor` solo para referencias
equivalentes a componentes registrados; las desconocidas fallan antes de convertir.

Los resultados registran definición declarada, argumentos efectivos y defaults,
modelo, recursos, SHA-256 declarado y hashes calculados de los archivos usados.
Se conservan selección, semillas, historial, hashes del código/dataset y versiones.
Los pesos se cargan y liberan secuencialmente. Un fallo de muestra se registra como
error; no se transforma en una predicción para mejorar las métricas.

Las métricas diagnósticas incluyen accuracy, macro-F1, cobertura, confusión y
evidencia. La compresión mide reducción y recall de evidencia, sin demostrar
capacidad de reparación. Las métricas de decisión incluyen acciones, retry sobre
fallos reales y coste. Las latencias por etapa no incluyen carga y scoring;
end-to-end mide `pipeline.run()`, sin HTTP ni cliente. RAM no se mide actualmente.

# 4. Resultados y discusión

Esta tarea demuestra funcionamiento de la infraestructura mediante tests, no una
mejora diagnóstica ni ahorro económico real. No se ha ejecutado EVAL para seleccionar
parámetros ni se han medido inferencia masiva, p95 o memoria con los pesos reales.
Los resultados de verificaciones de software se detallan en el informe de entrega.

Se conserva el modelo económico del enunciado:

| Acción | Coste base | Penalización |
|---|---|---|
| retry | 0,15 € | +3 € si el fallo real es test/type/build |
| local-fix | 0,15 € | +1 € si no resuelve el fallo |
| escalate | 1,20 € | Ninguna adicional |
| needs-human | 4 € | Ninguna adicional |

Un local-fix fallido cuesta 1,15 €, menos que escalar: existe un incentivo económico
que no debe interpretarse como permiso para correcciones injustificadas. Retry sobre
otras clases no tiene penalización adicional; needs-human siempre es más caro; y
no se contabilizan inferencia, entrenamiento ni mantenimiento. El evaluador informa
intervalos de coste para local-fix y escenarios hipotéticos explícitos, no una tasa
de éxito observada.

# 5. Conclusiones, limitaciones y trabajo futuro

La construcción central permite evaluar y servir las mismas definiciones. No
recomendaría todavía producción sin medir calidad, seguridad, memoria y latencia
en el hardware objetivo, implementar timeout/fallback del consumidor y definir
las correcciones mecánicas realmente disponibles.

Se mantienen tres niveles de suficiencia: económica (mejor que escalar siempre),
tecnológica (valor frente a reglas) y empresarial (beneficio superior a operar y
mantener el sistema). El éxito de los tests solo cubre parte del segundo nivel.

Trabajo pendiente:

- Publicar y verificar los assets con hashes reales y scripts de adquisición.
- Medir p95/RAM y establecer límites operativos, cancelación y tratamiento de colas.
- Implementar el cliente TypeScript y su timeout/fallback en una tarea separada.
- Calibrar confianza y separar abstención semántica de fallo de generación.
- Revisar unknown y posibles ambigüedades con mejores etiquetas, sin contaminar EVAL.
- Añadir validación interna para SFT antes de optimizar hiperparámetros.
- Definir capacidades de local-fix y medir resolución real, no solo causa/acción.
- Evaluar cuánto contexto resolutivo necesita un agente y si puede recuperar el log completo.

La alternativa Rust y los clasificadores discriminativos quedan como futuras
comparaciones, no como requisitos de esta implementación. Las preguntas para la
empresa siguen siendo qué ahorro considera suficiente, qué fallos predominan y
qué acciones mecánicas y acceso a contexto están disponibles.
