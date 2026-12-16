# Decisiones y límites de ci-triage

Este documento explica cómo se han interpretado las ambigüedades del
[enunciado](docs/ENUNCIADO.md), qué se ha implementado y qué queda pendiente.

## Objetivo y alcance

La pregunta es si un modelo local ajustado puede reducir el trabajo del modelo frontera sin esconder fallos reales. Hay dos oportunidades: evitar consultas innecesarias y reducir el contexto de las consultas que siguen haciendo falta.

La entrega se centra en **diagnosticar y recomendar una acción**. No ejecuta reintentos ni reparaciones. Por tanto, evalúa decisiones, pero no demuestra que estas resuelvan los fallos ni que el ahorro estimado se materialice en producción.

## Resumen de la solución

La arquitectura de `ci-triage` se basa en la composición de tres componentes funcionalmente diferenciados e intercambiables:

```text
TriageRequest
    │
    ▼
Compressor -> Reducción del log
    │
    ▼
Diagnoser -> Diagnóstico y acción propuesta
    │
    ▼
DecisionPolicy -> Determinación de la acción final
    │
    ▼
TriageResult
```

El sistema selecciona líneas, diagnostica la causa y aplica una política de decisión. Se comparan reglas, Qwen3 base y ajustado con LoRA; el modelo frontera sirve como referencia externa. Se prioriza la simplicidad: el modelo debe demostrar valor adicional frente a las reglas.

Se descartó RTK para comprimir porque reescribir el log dificulta conservar evidencias literales. Se eligió un modelo generativo frente a clasificación sola para producir también evidencias y explicación. La inferencia local usa llama.cpp.

## Decisiones ante las ambigüedades

### Un resumen útil para diagnosticar puede no bastar para reparar

La compresión se evalúa para diagnosticar: reducción de tokens, evidencia y calidad del diagnóstico. El criterio es conservar contexto cuando ayude a esa tarea. No se ha probado que el resumen baste para reparar ni se ha definido cómo recuperar el log completo cuando resulte insuficiente.

### Un timeout no demuestra que el test sea flaky

Las fronteras entre `test`, `build`, `infra` y `flaky` son ambiguas. Un timeout puede proceder del código, de la prueba o del entorno; que el siguiente intento pase tampoco identifica por sí solo la causa.

Se prefiere `unknown` a una explicación injustificada. El profesor y la revisión humana siguen los mismos criterios sobre los logs originales. La información de intentos posteriores puede ayudar a etiquetar, pero no se proporciona en inferencia.

### La causa no determina una única acción correcta

Un flaky puede admitir `retry` o `escalate`. Un lint solo es reparable localmente si existen las herramientas y permisos adecuados. La coincidencia con la acción anotada mide acuerdo con una referencia, no éxito de resolución.

La **política actual**, que exige evidencia y umbrales de confianza, es más limitada que las acciones admitidas en el etiquetado:

| Situación diagnosticada | Acción actual |
| --- | --- |
| `flaky`, con explicación y ningún retry previo para el mismo `headSha` | `retry` |
| `lint` | `local-fix` |
| Otras causas o condiciones insuficientes | `escalate` |

La política no utiliza la acción propuesta por el modelo, no reintenta `infra` y no emite `needs-human`, aunque ambas posibilidades aparezcan en las referencias.
La confianza del modelo local es una constante de la prueba de concepto, no una probabilidad calibrada.

**Pendiente:** comprobar capacidades reales antes de autorizar `local-fix` y especificar qué corrección ejecutar. Clasificar como lint no demuestra que exista una reparación automática segura.

### La CLI necesita los mismos datos que HTTP

El ejemplo `ci-triage < log.txt` omite los metadatos e historial exigidos por el contrato. Se ha priorizado el contrato: **CLI y HTTP reciben el mismo JSON completo**, sin inventar datos para un log aislado. Omitir `previousAttempts` produce un error de validación; evitar reintentos repetidos depende del historial que envíe el consumidor.

En evaluación se declara la suposición de primer triage cuando falta historial.
No se presenta como un hecho observado. Python se eligió por integración y tiempo. El cliente TypeScript permite comparar las respuestas HTTP con las anotaciones del dataset.

### Menor coste calculado no significa mejor decisión

Se mantienen las tarifas del enunciado. **Escalar siempre cuesta 120 €/100 fallos**.
En la tabla Markdown se supone que `local-fix` funciona cuando la referencia es `lint` con acción `local-fix`; en otro caso se aplica la penalización. No es un éxito comprobado mediante reparaciones.

El modelo económico tiene incentivos discutibles: un `local-fix` fallido cuesta 1,15 €, menos que escalar (1,20 €), y algunos reintentos inútiles no se penalizan. Tampoco incluye el trabajo posterior al fracaso, inferencia, entrenamiento o mantenimiento. No se usan esas anomalías para justificar acciones sin evidencia. El ahorro por reducir tokens es distinto del coste fijo por acción de la prueba.

El **3 %** se calcula sobre causas de referencia `test`, `type` y `build`, no sobre las predicciones. Reintentar solo cuando el modelo dice `flaky` no garantiza cumplirlo: el diagnóstico puede equivocarse.

## Qué está cubierto y qué queda pendiente

| Requisito | Estado de la entrega |
| --- | --- |
| Dataset y revisión humana | Mínimos cubiertos según la [ficha del dataset](data/DATASHEET.md): 386 logs, 10 repositorios, varios ecosistemas incluido TypeScript y 128 revisiones manuales. |
| Evidencia literal y numerada | Implementado y probado. Garantiza trazabilidad, no la corrección del diagnóstico. |
| No repetir retry para el mismo SHA | Implementado y probado con el historial recibido: bloquea cualquier retry anterior para ese SHA. |
| Fallo o demora sin bloquear | El cliente TypeScript devuelve `escalate` ante errores o tras 10 s de espera. El servidor puede seguir procesando la petición. |
| Evaluación de las cuatro alternativas | Hay resultados. `make eval` ejecuta los locales; la comparación con frontera requiere `make eval-with-frontier-reference`. |
| Privacidad | La inferencia local no envía logs fuera. Profesor y frontera son experimentos externos explícitos, no candidatos de producción local. |
| Latencia, memoria y límite del 3 % | Medidos por configuración; no cumplidos de forma general. |


Los datos se curaron para reducir repeticiones y se dividieron en TRAIN/EVAL
(289/97): desarrollo en TRAIN y comparación final en EVAL. No se conoce la distribución de fallos de la empresa ni se han revisado todas las etiquetas. Cumplir los mínimos no demuestra representatividad ni ausencia de sobreajuste.

## Resultados

| experimento | split | intentadas | válidas | errores | reducción_tokens | recall_evidencia | diagnosis_accuracy | diagnosis_macro_f1 | decision_accuracy | decision_macro_f1 | pico_RSS_GB | p95_ms | coste_100 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| flash-lite/identity-frontier | eval | 97 | 96 | 1 | -0.0561 | 1.0000 | 0.7083 | 0.6524 | 0.5938 | 0.4836 | — | 3242.42 | 167.29 |
| flash-lite/head-tail-frontier | eval | 97 | 97 | 0 | 0.9756 | 0.7248 | 0.6495 | 0.5835 | 0.6907 | 0.4883 | — | 1098.25 | 164.33 |
| flash-lite/positive-frontier | eval | 97 | 97 | 0 | 0.9932 | 0.6320 | 0.7113 | 0.6496 | 0.7732 | 0.4786 | — | 1013.11 | 140.88 |
| production_eval/positive-rules | eval | 97 | 97 | 0 | 0.9932 | 0.6320 | 0.5979 | 0.4731 | 0.8557 | 0.3137 | 0.4830 | 554.07 | 118.92 |
| production_eval/qwen3-base-1-7 | eval | 97 | 97 | 0 | 0.9935 | 0.6220 | 0.3402 | 0.3013 | 0.7835 | 0.4112 | 2.9341 | 22075.09 | 112.06 |
| production_eval/qwen3-tuned-1-7 | eval | 97 | 97 | 0 | 0.9935 | 0.6220 | 0.5876 | 0.5208 | 0.8351 | 0.3631 | 2.9378 | 20313.47 | 115.52 |
| production_eval/qwen3-base-0-6 | eval | 97 | 97 | 0 | 0.9935 | 0.6220 | 0.1340 | 0.0818 | 0.5052 | 0.1879 | 1.7714 | 14514.68 | 150.00 |
| production_eval/qwen3-tuned-0-6 | eval | 97 | 97 | 0 | 0.9935 | 0.6220 | 0.3814 | 0.2447 | 0.8454 | 0.2291 | 1.7731 | 14156.07 | 120.00 |

## Qué permiten concluir los resultados

En la [tabla EVAL guardada](tabla.md), las reglas cuestan unos **118,92 €/100** frente a 120 € por escalar siempre: el ahorro estimado es pequeño. El ajuste mejora el diagnóstico frente al modelo base, pero no demuestra por sí solo una solución mejor que las reglas en coste, seguridad y tiempo.

Todos los Qwen superan el p95 de 10 segundos en esa ejecución: registran **14–22 s**, frente a **0,55 s** de las reglas. La RSS observada queda bajo 6 GB.

Sobre los 50 fallos reales de EVAL, las reglas y ambos modelos ajustados tienen **0 reintentos incorrectos**; el base de 1.7B tiene **2 (4 %)** y el de 0.6B, **23 (46 %)**. Los modelos base incumplen el límite empírico del 3 %. Cero errores en esta muestra tampoco garantiza una tasa inferior al 3 % en producción; solo 18 de esos 50 casos están revisados manualmente.

La compresión es prometedora, pero reducir alrededor del 99 % de los tokens no significa conservar toda la información: el recall de evidencia anotada ronda el 63 % con reglas positivas. No se ha demostrado suficiencia para reparar. La calidad y el coste se calculan sobre llamadas válidas; deben leerse junto a los errores registrados.



## Conclusiones

Considero que los experimentos realizados permiten extraer varias conclusiones interesantes, tanto sobre los métodos implementados como sobre las posibilidades de desarrollo futuro de `ci-triage`.

### Utilidad del compresor

Me parece particularmente interesante la capacidad del compresor para identificar las partes más relevantes del log de manera algorítmica, sin necesidad de recurrir a modelos neuronales. El uso de reglas deterministas permite, además, realizar este proceso con una latencia muy reducida.

La solución propuesta presenta tres compresores:

- Identity: preserva todo el contenido del log original.

- Base: conserva las partes inicial y final del log.

- Positive Rules: utiliza expresiones regulares para extraer información potencialmente relevante.

La siguiente tabla muestra los costes obtenidos al utilizar estos tres compresores sobre una selección de muestras de EVAL con el modelo frontera google/gemini-4-neon:

| Configuración | Peticiones | Coste  |
|---------------|-----------:|-------:|
| Identity      |         16 | $6,576 |
| Base          |         16 | $0,545 |
| Positive Rules|         16 | $0,361 |
| **Total**     |     **48** | **$7,482** |

Identity representa el 87,9 % del coste total, lo que pone de manifiesto el potencial económico de la compresión.

Sin embargo, lo más interesante no es únicamente la reducción del coste, sino que esta no parece comprometer sustancialmente la capacidad diagnóstica del modelo frontera cuando se utiliza el compresor basado en reglas positivas, como muestran los experimentos realizados con Flash Lite:

![Compresion1](figures/compressor-frontier-1.png)
![Compresion2](figures/compressor-frontier-2.png)

Estos resultados sugieren que la compresión determinista de logs puede aportar valor de manera independiente al uso de modelos locales, reduciendo considerablemente el coste asociado a las consultas al modelo frontera.

### Diagnosis

Considero que el diagnóstico constituye el principal reto dentro del sistema `ci-triage`, puesto que la calidad de las decisiones está directamente condicionada por la capacidad de identificar correctamente la causa de los fallos.

Durante esta primera fase de experimentación se han evaluado modelos neuronales locales de diferentes tamaños, tanto preentrenados como ajustados mediante aprendizaje supervisado. Sin embargo, no ha sido posible satisfacer la restricción de latencia de p95 inferior o igual a 10 segundos.

![Latencia](figures/latency.png)

De nuevo, cabe destacar la baja latencia del sistema basado en reglas deterministas frente a los modelos neuronales.

En cuanto a la capacidad diagnóstica, el ajuste supervisado mejora considerablemente los resultados respecto a los respectivos modelos base. Aunque Qwen3-1.7B ajustado consigue superar al sistema determinista en Macro-F1, las reglas mantienen una accuracy ligeramente superior y una latencia considerablemente inferior.

![Latencia](figures/diagnosis-results.png)

Por tanto, si bien el ajuste supervisado demuestra ser efectivo, los resultados obtenidos no permiten justificar claramente el incremento de complejidad asociado a la incorporación de estos modelos neuronales.


### Validez del framework de experimentacion

Más allá de los métodos propuestos para esta primera fase de experimentación, considero importante destacar la modularidad y extensibilidad de `ci-triage`.

Aunque los resultados obtenidos con modelos locales no hayan justificado claramente su incorporación frente a una solución puramente determinista, considero que la principal contribución de `ci-triage` no consiste tanto en proporcionar una solución definitiva como en establecer un framework de experimentación sólido que permita evolucionar iterativamente hacia un producto final.

Una posible línea de trabajo sería abordar el diagnóstico mediante modelos neuronales discriminativos que, en lugar de generar texto, predigan directamente la causa de los fallos. También sería interesante explorar nuevos compresores, ampliar el catálogo de reglas deterministas y desarrollar políticas de decisión alternativas.

No obstante, antes de continuar incrementando la complejidad del sistema, considero necesario definir con mayor precisión el problema que se pretende resolver.

Las restricciones de los contratos del enunciado, la ambigüedad de las categorías de causas y acciones, y las limitaciones del modelo de costes son aspectos que deberían revisarse para ajustarlos mejor al entorno real de 540.

El framework de experimentación desarrollado permite abordar estas cuestiones de manera sistemática, evaluar el impacto de cada modificación y avanzar progresivamente hacia una solución apta para producción.

### ¿Lo pondría en producción?

Las principales dificultades de este trabajo han sido el desconocimiento de la población objetivo que debía representar el dataset, la ambigüedad de las etiquetas de diagnóstico y decisión, y las restricciones de hardware impuestas por el enunciado.

Para trasladar el sistema a un entorno de producción sería necesario disponer de un dataset representativo de los fallos de CI de 540, así como definir con mayor precisión las capacidades y necesidades operacionales de la empresa.

En su estado actual, **no pondría el sistema en producción**.

Aunque considero que merece la pena seguir explorando la utilización de modelos locales, los resultados de esta primera fase de experimentación sugieren que podría ser más rentable profundizar inicialmente en el desarrollo de sistemas deterministas de diagnóstico y decisión.

Los modelos frontera podrían desempeñar un papel interesante durante el desarrollo de estos sistemas, analizando grandes cantidades de logs comprimidos, identificando patrones recurrentes y proponiendo nuevas reglas diagnósticas. Estas reglas podrían evaluarse posteriormente de manera empírica e incorporarse al sistema sin incrementar sustancialmente la complejidad de la inferencia.


Antes de desplegar el sistema completo en producción, consideraría los siguientes pasos:

1. Obtener un nuevo dataset más representativo de la población objetivo de 540.

1. Reajustar el sistema determinista de reglas a las características de dicha población.

1. Relanzar los experimentos para evaluar los diferentes componentes sobre el nuevo dataset.

1. Definir un modelo de costes más ajustado al funcionamiento real de 540.

1. Ejecutar ci-triage en paralelo al sistema actual de 540, sin intervenir inicialmente sobre sus decisiones.

1. Definir e implementar las capacidades de reparación local disponibles, así como los mecanismos de validación de sus resultados.

1. Reevaluar empíricamente la reducción de costes y el comportamiento operacional de ambos sistemas. Si el ahorro obtenido justifica la complejidad introducida y se satisfacen las restricciones de seguridad, proceder a su despliegue en producción.

En definitiva, esta prueba identifica oportunidades importantes de optimización mediante la compresión de logs y demuestra el efecto positivo del ajuste supervisado sobre la capacidad diagnóstica de los modelos locales. Sin embargo, todavía no permite demostrar que la incorporación de estos modelos aporte un ahorro suficiente frente a una solución determinista que satisfaga todas las restricciones operacionales.

El valor de `ci-triage` reside, por tanto, tanto en las soluciones implementadas como en la infraestructura experimental desarrollada para continuar investigando el problema de manera reproducible e incremental.
