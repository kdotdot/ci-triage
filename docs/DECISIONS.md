# Decisiones y límites de ci-triage

Este documento explica cómo se han interpretado las ambigüedades del
[enunciado](docs/ENUNCIADO.md), qué se ha implementado y qué queda pendiente.
Parte principalmente de [DECISIONS_HUMAN.md](DECISIONS_HUMAN.md) y
[DECISIONS_HUMAN_V2.md](DECISIONS_HUMAN_V2.md).

## Objetivo y alcance

La pregunta es si un modelo local ajustado puede reducir el trabajo del modelo
frontera sin esconder fallos reales. Hay dos oportunidades: evitar consultas
innecesarias y reducir el contexto de las consultas que siguen haciendo falta.

La entrega se centra en **diagnosticar y recomendar una acción**. No ejecuta
reintentos ni reparaciones. Por tanto, evalúa decisiones, pero no demuestra que
estas resuelvan los fallos ni que el ahorro estimado se materialice en producción.

## Resumen de la solución

El sistema selecciona líneas, diagnostica la causa y aplica una política de
decisión. Se comparan reglas, Qwen3 base y ajustado con LoRA; el modelo frontera
sirve como referencia externa. Se prioriza la simplicidad: el modelo debe
demostrar valor adicional frente a las reglas.

Se descartó RTK para comprimir porque reescribir el log dificulta conservar
evidencias literales. Se eligió un modelo generativo frente a clasificación sola
para producir también evidencias y explicación. La inferencia local usa llama.cpp.

## Decisiones ante las ambigüedades

### Un resumen útil para diagnosticar puede no bastar para reparar

La compresión se evalúa para diagnosticar: reducción de tokens, evidencia y
calidad del diagnóstico. El criterio es conservar contexto cuando ayude a esa
tarea. No se ha probado que el resumen baste para reparar ni se ha definido cómo
recuperar el log completo cuando resulte insuficiente.

### Un timeout no demuestra que el test sea flaky

Las fronteras entre `test`, `build`, `infra` y `flaky` son ambiguas. Un timeout
puede proceder del código, de la prueba o del entorno; que el siguiente intento
pase tampoco identifica por sí solo la causa.

Se prefiere `unknown` a una explicación injustificada. El profesor y la revisión
humana siguen los mismos criterios sobre los logs originales. La información de
intentos posteriores puede ayudar a etiquetar, pero no se proporciona en inferencia.

### La causa no determina una única acción correcta

Un flaky puede admitir `retry` o `escalate`. Un lint solo es reparable localmente
si existen las herramientas y permisos adecuados. La coincidencia con la acción
anotada mide acuerdo con una referencia, no éxito de resolución.

La **política actual**, que exige evidencia y umbrales de confianza, es más
limitada que las acciones admitidas en el etiquetado:

| Situación diagnosticada | Acción actual |
| --- | --- |
| `flaky`, con explicación y ningún retry previo para el mismo `headSha` | `retry` |
| `lint` | `local-fix` |
| Otras causas o condiciones insuficientes | `escalate` |

La política no utiliza la acción propuesta por el modelo, no reintenta `infra`
y no emite `needs-human`, aunque ambas posibilidades aparezcan en las referencias.
La confianza del modelo local es una constante de la prueba de concepto, no una
probabilidad calibrada.

**Pendiente:** comprobar capacidades reales antes de autorizar `local-fix` y
especificar qué corrección ejecutar. Clasificar como lint no demuestra que exista
una reparación automática segura.

### La CLI necesita los mismos datos que HTTP

El ejemplo `ci-triage < log.txt` omite los metadatos e historial exigidos por el
contrato. Se ha priorizado el contrato: **CLI y HTTP reciben el mismo JSON completo**,
sin inventar datos para un log aislado. Omitir `previousAttempts` produce un error
de validación; evitar reintentos repetidos depende del historial que envíe el consumidor.

En evaluación se declara la suposición de primer triage cuando falta historial.
No se presenta como un hecho observado. Python se eligió por integración y tiempo;
esa elección no sustituye el cliente TypeScript solicitado, que sigue pendiente.

### Menor coste calculado no significa mejor decisión

Se mantienen las tarifas del enunciado. **Escalar siempre cuesta 120 €/100 fallos**.
En la tabla Markdown se supone que `local-fix` funciona cuando la referencia es
`lint` con acción `local-fix`; en otro caso se aplica la penalización. No es un
éxito comprobado mediante reparaciones.

El modelo económico tiene incentivos discutibles: un `local-fix` fallido cuesta
1,15 €, menos que escalar (1,20 €), y algunos reintentos inútiles no se penalizan.
Tampoco incluye el trabajo posterior al fracaso, inferencia, entrenamiento o
mantenimiento. No se usan esas anomalías para justificar acciones sin evidencia.
El ahorro por reducir tokens es distinto del coste fijo por acción de la prueba.

El **3 %** se calcula sobre causas de referencia `test`, `type` y `build`, no
sobre las predicciones. Reintentar solo cuando el modelo dice `flaky` no garantiza
cumplirlo: el diagnóstico puede equivocarse.

## Qué está cubierto y qué queda pendiente

| Requisito | Estado de la entrega |
| --- | --- |
| Dataset y revisión humana | Mínimos cubiertos según la [ficha del dataset](data/DATASHEET.md): 386 logs, 10 repositorios, varios ecosistemas incluido TypeScript y 128 revisiones manuales. |
| Evidencia literal y numerada | Implementado y probado. Garantiza trazabilidad, no la corrección del diagnóstico. |
| No repetir retry para el mismo SHA | Implementado y probado con el historial recibido: bloquea cualquier retry anterior para ese SHA. |
| Fallo o demora sin bloquear | Parcial: hay fallback ante excepciones de ejecución. Faltan el cliente y el límite total de inferencia; el timeout del socket no basta. |
| Evaluación de las cuatro alternativas | Hay resultados. `make eval` ejecuta los locales; la comparación con frontera requiere `make eval-with-frontier-reference`. |
| Privacidad | La inferencia local no envía logs fuera. Profesor y frontera son experimentos externos explícitos, no candidatos de producción local. |
| Latencia, memoria y límite del 3 % | Medidos por configuración; no cumplidos de forma general. |
| Documentación pendiente | Acreditar licencia comercial de los modelos, horas reales de GPU y exportar sesiones de IA. Los documentos generados no sustituyen ese registro. |

Los datos se curaron para reducir repeticiones y se dividieron en TRAIN/EVAL
(289/97): desarrollo en TRAIN y comparación final en EVAL. No se conoce la
distribución de fallos de la empresa ni se han revisado todas las etiquetas.
Cumplir los mínimos no demuestra representatividad ni ausencia de sobreajuste.

## Qué permiten concluir los resultados

En la [tabla EVAL guardada](tabla.md), las reglas cuestan unos **118,92 €/100**
frente a 120 € por escalar siempre: el ahorro estimado es pequeño. El ajuste mejora
el diagnóstico frente al modelo base, pero no demuestra por sí solo una solución
mejor que las reglas en coste, seguridad y tiempo.

Todos los Qwen superan el p95 de 10 segundos en esa ejecución: registran **14–22 s**,
frente a **0,55 s** de las reglas. La RSS observada queda bajo 6 GB; no certifica
el pico absoluto ni el cumplimiento en el hardware de 16 GB exigido.

Sobre los 50 fallos reales de EVAL, las reglas y ambos modelos ajustados tienen
**0 reintentos incorrectos**; el base de 1.7B tiene **2 (4 %)** y el de 0.6B,
**23 (46 %)**. Los modelos base incumplen el límite empírico del 3 %. Cero errores
en esta muestra tampoco garantiza una tasa inferior al 3 % en producción;
solo 18 de esos 50 casos están revisados manualmente.

La compresión es prometedora, pero reducir alrededor del 99 % de los tokens no
significa conservar toda la información: el recall de evidencia anotada ronda
el 63 % con reglas positivas. No se ha demostrado suficiencia para reparar.
La calidad y el coste se calculan sobre llamadas válidas; deben leerse junto a
los errores registrados.

## ¿Lo pondría en producción?

**No con decisiones automáticas.** Consideraría un piloto que registre
recomendaciones sin ejecutarlas, empezando por la alternativa más simple.
Antes de automatizar exigiría:

- Cliente con timeout y fallback, e historial fiable por commit.
- Correcciones locales disponibles y validación de su resultado.
- Más datos representativos y revisados para comprobar seguridad, y mediciones
  de memoria y latencia en el hardware objetivo.
- Acordar qué ahorro justifica la complejidad y qué información necesita el agente
  para resolver el fallo tras recibir el resumen.

La prueba identifica oportunidades de compresión y mejoras por ajuste, pero aún
no demuestra una solución local que reúna todas las condiciones operativas y
aporte ahorro suficiente.
