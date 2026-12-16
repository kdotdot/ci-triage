# 1. Introduccion

<!-- Preguntas de investigacion -->

La pregunta central de la prueba es esta:

**RQ:**
```
¿un modelo local, con algún tipo de ajuste, quita suficiente trabajo al modelo frontera sin esconder fallos reales?
```

RQ extras:

1. ¿Tenemos un dataset suficientemente diverso y fiable?

RQ1	¿Qué proporción de los fallos de CI puede resolverse sin recurrir a un modelo frontera?
RQ2	¿En qué medida puede reducirse un log sin perder información diagnóstica? (¿y resolutiva?)
RQ3	¿Son suficientes las reglas deterministas para clasificar los fallos y seleccionar acciones económicamente eficientes?
RQ4	¿Qué valor incremental aporta un modelo local frente a las reglas deterministas?
RQ5	¿Qué valor incremental aporta el ajuste frente al mismo modelo con prompting?
RQ6	¿Qué configuración minimiza el coste esperado cumpliendo las restricciones de seguridad, latencia y memoria?


<!-- Contexto -->

Informacion diagnostica vs informacion resolutiva. Un preprocesador que conserva únicamente la información diagnóstica puede resultar excelente para el clasificador local, pero insuficiente para el agente encargado de corregir el código. Tambien se podria categorizar el resto informacion como Contextual (Versión del compilador..), Redundante(Mensajes duplicados) o irrelevante (Progreso de una descarga exitosa).

Dentro de los logs existe MUCHA informacion redundante e irrelevante. Dependiendo del objetivo se debera eliminar la informacion diagnostica y contextual o no. Pero podria existir una reduccion de tokens MUY significativa simplemente eliminando la informacion redundante o irrelevante.

A fin de acotar el trabajo nos centramos en la tarea de diagnosis de errores y toma de decisiones posteriores en lugar de centrarnos en la resolucion de dichos errores. Esto tiene una implicacion directa en el compresor de contexto. El objetivo es maximizar la informacion diagnostica sin evaluar la captacion de informacion resolutiva o de contexto.



# 2. Trabajos relacionados

# 3. Metodologia

<!-- Definicion del problema -->

Tenemos que determinar experimentalmente cuál es el sistema de menor complejidad capaz de reducir el coste del triage de CI sin incumplir las restricciones operativas y de seguridad. No simplemente entrenar un modelo local para clasificar logs de CI. La complejidad debe estar justificada por el valor incremental que aporta.

<!-- Hipotesis -->

ID	Hipótesis
H1	Una proporción de los fallos de CI admite acciones automáticas que evitan la intervención del agente frontera.
H2	Es posible reducir sustancialmente el contexto sin degradar significativamente la capacidad diagnóstica.
H3	Las reglas deterministas son suficientes para identificar determinadas clases de fallos y seleccionar acciones eficientes.
H4	Un modelo local preentrenado aporta valor incremental respecto a las reglas deterministas.
H5	El ajuste del modelo local mejora su rendimiento operacional respecto al modelo sin ajustar.
H6	Existe al menos una configuración de triage que reduce el coste respecto al escalado sistemático y cumple las restricciones establecidas.


## 3.1 Adquisición de datos

La composición final, las distribuciones y los comandos de generación se documentan en data/DATASHEET.md.

### Muestreo

Se descargan logs públicos de GitHub Actions y sus metadatos mediante la API. Se selecciona como máximo un job por run. Ante la escasez de muestras lint y flaky, se realiza una adquisición dirigida para reforzar estas clases.

No se conoce la distribución real de fallos de la empresa. El objetivo no es construir un dataset artificialmente equilibrado, sino representar una diversidad suficiente de mecanismos de fallo.

### Etiquetado

Se utiliza un modelo frontera como profesor, complementado con anotación y verificación humana bajo los mismos criterios.

Los inputs superiores a 1 MB se omiten durante el etiquetado remoto, sin truncarlos, y pueden anotarse manualmente.

El etiquetado se realiza sobre los logs originales y sus metadatos, independientemente del preprocesador de inferencia.

### Ambigüedad de las causas

Las categorías del enunciado presentan ambigüedades, particularmente entre build, test, infra y flaky.

Un test mal diseñado no es necesariamente flaky. Tampoco el éxito de un intento posterior con el mismo código demuestra por sí solo que el fallo sea atribuible a la inestabilidad del test.

Ejemplo real del dataset de Vite:

```
FAIL playground/hmr/__tests__/hmr.spec.ts
Error: Timeout waiting for browser logs.
Waiting for: /hot updated/
```

El timeout puede deberse a un defecto funcional, un problema de sincronización del test, un fallo de infraestructura o un problema de construcción. El mensaje describe la manifestación, pero no establece la causa.

Ante la ausencia de evidencia adicional, se utiliza unknown. Se prioriza la fiabilidad de las etiquetas frente a la especificidad diagnóstica, lo que explica parcialmente la elevada representación de esta clase.

### Ambigüedad de las acciones de referencia

La etiqueta de acción no constituye necesariamente una verdad absoluta equivalente a la etiqueta de causa.

Un fallo flaky puede admitir tanto retry como escalate. El primero puede ser económicamente preferible, pero eso no convierte automáticamente al segundo en incorrecto.

Asimismo, un fallo lint puede admitir una corrección mecánica cuya ejecución dependa de las capacidades del consumidor.

La elegibilidad de una acción no garantiza su viabilidad operacional ni la resolución efectiva del fallo.

### Curación

Objetivos:

- Reducir la redundancia diagnóstica.
- Preservar la diversidad de mecanismos de fallo.
- Mejorar la representación relativa de las clases minoritarias.
- Reducir la sobrerrepresentación de determinados repositorios.

Se identifican familias diagnósticas mediante similitud de Jaccard sobre los tokens normalizados de rootCause y las líneas originales referidas en evidenceLines.

Tras varias iteraciones de análisis de sensibilidad y revisión humana, se establece un máximo de dos muestras por familia. Se prioriza la cobertura de acciones y la conservación de anotaciones revisadas por humanos.

El dataset curado se materializa de forma independiente, conservando los logs originales, las anotaciones vigentes, los metadatos y la trazabilidad.

### Split

Se establece una división TRAIN/EVAL del 75/25, posterior al etiquetado y la curación.

La estratificación considera causa, acción, combinación causa/acción, repositorio y revisión humana.

Las particiones quedan congeladas. La selección de configuraciones y el desarrollo posterior se realizan exclusivamente sobre TRAIN.



## 3.2 Compresión de contexto: Extraer información relevante del log

Distinguimos cinco tipos de informacion dentro de los logs:
1. **Diagnostica**: Permite determinar la causa del fallo. E.g.:

`TypeError: Expected number, received string.`

2. **Resolutiva**: Permite resolver el fallo. E.g.:

`Convert the argument to number using Number(value).`

3. **Contextual**: Proporciona información sobre las circunstancias del fallo. E.g.:

`Function: calculatePrice`

4. Redundante: Informacion duplicada. E.g.:

`Received string instead of number.`

5. Irrelevante: Lineas no informativas. E.g.:

`[██████████░░░░░░░░░░] 50% completed`

Los logs contienen una cantidad considerable de información redundante e irrelevante. Aunque, dependiendo del objetivo, puede resultar conveniente descartar determinados tipos de información, la mera eliminación de contenido redundante e irrelevante podría suponer una reducción muy significativa del número de tokens sin comprometer la información de interés.

El pre-procesador debe reducir la cantidad de ruido (lineas que no aportan informacion) sin perder informacion diagnostica (y resolutiva) sobre la causa del problema. Es necesario que conserve la trazabilidad del log original.

Dado que los logs pueden alcanzar varios MB y existen restricciones estrictas de memoria y latencia, se introduce un preprocesador para reducir el contexto de entrada. Esta decisión busca hacer viable la inferencia local sin recurrir a técnicas de procesamiento más complejas, como el procesamiento por fragmentos o la extracción incremental.

Preguntas asociadas:
  - Puede el pre-procesador identificar causas sin necesidad de utilizar un modelo de lenguaje? En otras palabras, puede comportarse como Clasificador Determinista?
  - Hasta que punto se puede reducir la cantidad de tokens que se envian al modelo frontera sin perder la efectividad de este?

Debe conservar la trazabilidad.

no incluido de momento:
Segmentación
Protección diagnóstica independiente
Gestión adaptativa del presupuesto de tokens


Comportamiento del filtro inicial:
Una línea se conserva salvo que podamos identificarla como ruido mediante alguna regla explícita


Dos ideas originalmente:

-(1) Usar expresiones regulares, ya sea mediante RTK+TOML o python re

-(2) Separarar el log por comandos ejecutados, usando los bloques de ejecucion de gh actions, despues usar herramientas de rtk especificas. Fallback a (1) si no se reconoce el comando. Problema posible: trazabilidad:

Introducir los IDs antes de RTK potencialmente hace que RTK deje de reconocer los patrones originales.

RTK agrupa, reescribe o resume información. Recuperar las referencias pasaria a ser un proceso heuristico.


## 3.3 Diagnóstico: Identificar la causa de un fallo

<!-- Problema de clasificacion -->

### Clasificador determinista

La versión inicial del clasificador determinista presentaba una cobertura diagnóstica del 14,53 % y un Macro-F1 de 0,1678 sobre TRAIN, reflejando un comportamiento excesivamente conservador.

Tras ampliar el catálogo de reglas diagnósticas, introducir mecanismos de detección de inestabilidad y modificar la resolución de conflictos entre evidencias, la cobertura aumentó hasta el 30,80 % y el Macro-F1 hasta 0,2939.

### Clasificadores neuronales

PyTorch	Operaciones tensoriales, gradientes y entrenamiento en GPU
Transformers	Arquitectura Qwen3, tokenizador y carga de pesos preentrenados
PEFT	Ajuste eficiente de parámetros mediante LoRA y otros métodos

(Parameter-Efficient Fine-Tuning) permite entrenar pequeños adaptadores mientras los pesos originales permanecen congelados.

TRL	Abstracciones para entrenar modelos de lenguaje, como SFTTrainer

TRL simplifica el entrenamiento supervisado de modelos generativos. No es estrictamente necesario: podríamos implementar el entrenamiento con PyTorch o utilizar Trainer de Transformers, pero requeriría más trabajo.


Backend de inferencia: llama.cpp. Multiplataforma.
Ninguna de estas cuatro bibliotecas será necesaria en el entorno final de inferencia con llama.cpp.

El contrato interno Diagnosis incorpora un atributo opcional proposed_action, mediante el cual los diagnosticadores generativos pueden proponer directamente una acción asociada al mecanismo de fallo identificado.

La responsabilidad de seleccionar la acción definitiva permanece en la política de decisión. Cuando el diagnosticador no proporciona una propuesta, como sucede en la implementación determinista, la política infiere una acción candidata mediante reglas. Cuando existe una propuesta explícita, esta se somete al mismo mecanismo de autorización.

Este diseño permite explorar la capacidad de razonamiento operacional de los modelos generativos sin delegar en ellos el cumplimiento de las restricciones de seguridad.

La implementación constituye una prueba de concepto. La ausencia de confianza calibrada, la imposibilidad de verificar independientemente el contenido de las evidencias desde la política y la falta de mecanismos de reparación efectivamente ejecutados limitan el alcance de las conclusiones.

Como trabajo futuro, se plantea estudiar políticas de autorización basadas en evidencias verificables, capacidades operacionales explícitas y estimaciones calibradas del riesgo asociado a cada intervención.

#### Modelo local sin ajuste

Qwen3-1.7B generativo, ajuste supervisado mediante LoRA e inferencia con llama.cpp en GGUF Q4_K_M

#### Model local con ajuste

¿Modelo generativo o cabeza de clasificación?

Se prioriza el modelo generativo, porque queremos producir todos los campos de Diagnosis, no únicamente una categoría.

#### Modelo frontera

## 3.4 Decisión: Seleccionar la acción adecuada

<!-- La relación entre cause y action es tu decisión de diseño. Explícala en DECISIONS.md. -->

**Restricción dura:** como máximo el 3 % de los fallos reales (`test`, `type`, `build`) termina en `retry`.

La restricción dura incluye test, type y build; no incluye infra, flaky, lint ni unknown, y se aplica a retry, no a local-fix. Esto no implica que las demás categorías sean inocuas.

Política de decisión: elegibilidad de las acciones de referencia (v4).

| Cause | retry | local-fix | escalate | needs-human |
|---|---|---|---|---|
| flaky | Sí | No | Sí | Sí |
| lint | No | Sí | Sí | Sí |
| type | No | No | Sí | Sí |
| test | No | No | Sí | Sí |
| build | No | No | Sí | Sí |
| infra | Sí | No | Sí | Sí |
| unknown | No | No | Sí | Sí |

Elegibilidad no equivale a obligatoriedad. Retry requiere indicios de recuperabilidad; local-fix requiere indicios de una corrección mecánica segura; needs-human requiere una intervención humana necesaria respaldada por evidencia. Escalate es el fallback. El profesor y el anotador humano usan los mismos criterios y no necesitan `--first-triage` ni `--local-fix-capabilities`. No se añade historial simulado ni se inventan capacidades. Un log parcial genera cautela, no una prohibición automática. Los reintentos históricos solo corroboran la causa retrospectiva; la acción se elige con la evidencia disponible al fallo.

En producción se conserva el campo `previousAttempts` del contrato y se impide retry consecutivo para el mismo SHA; ante historial desconocido se escala. Las capacidades efectivamente implementadas se verifican antes de autorizar local-fix. La etiqueta de referencia no demuestra resolución ni autoriza ejecutar una acción. El 3 % se mide sobre causas reales verificadas, no sobre las causas predichas.

Existen casos en los que type build o incluso test podrian solucionarse de manera automatica (local-fix). Type: Regeneracion de tipos desactualizados. Buid: Cache corrupta o lockfile desactualizado. Se plantea de momento como future-work.

### Local fix capabilities

local-fix no debería ser una acción abstracta. Su viabilidad depende de las capacidades reales del sistema consumidor.

Aplicar Prettier, Aplicar Ruff format, Aplicar ESLint --fix...

hay una ambigüedad: ¿cómo sabe el consumidor qué operación debe realizar cuando recibe local-fix?


pnpm exec oxlint --fix .


```json
{
  "localFixCapabilities": [
    {
      "tool": "oxlint",
      "mode": "safe-fix"
    }
  ]
}
```

## 3.5 Integración

```
- La calidad del servicio y del cliente TypeScript: contrato, tests, errores y facilidad para cambiar el modelo.
```

Dentro del enunciado aparece mencionado unicamente en una linea un "cliente TypeScript". El requisito no aparece en ningun otro sitio. Por tanto, he decidido hacer el servicio en Python para que haya menos problemas a la hora de integrarlo con el resto de mi codigo. Se podria haber hecho en typescript pero creo que Python es correcto tambien.

sí menciona explícitamente la calidad del cliente TypeScript como criterio de evaluación y proporciona una interfaz para este:

```typescript
export interface CiTriagePort {
  triage(request: TriageRequest): Promise<TriageResult>;
}
```

```
- CLI: `ci-triage < log.txt` con salida JSON.
```

Que pasa con el resto de metadatos de TriageRequest? Asumo que es un error del enunciado. El programa en version CLI tomara los mismos datos que el servidor HTTP.

Cuando no estén disponibles los metadatos necesarios para determinar si ya se ha realizado un reintento, adoptaría una política conservadora que no autorice retry

### Tests
TODO


## 3.6 Evaluación

Evaluacion del sistema de diagnostico, de la politica de decision y del sistema de compresion de logs

#### Evaluacion de Diagnostico

Utilizamos las etiquetas del dataset como ground truth

Las principales métricas serían macro-F1, precision, recall, accuracy y matriz de confusión. Los errores de clasificación deben interpretarse también en términos de sus consecuencias posteriores.

Confundir type con test tiene un impacto operacional diferente de confundir test con flaky.

#### Evaluacion de Decision

La etiqueta de acción no debería tratarse necesariamente como una verdad absoluta equivalente a la etiqueta de causa.

un fallo flaky puede admitir dos acciones correctas:
- retry, si está permitido y existen suficientes indicios.
- escalate, si ya se realizó un reintento o existe demasiada incertidumbre.

La primera será económicamente preferible, pero eso no convierte automáticamente la segunda en incorrecta.

Métrica	Qué mide
Coste por 100 fallos	Eficiencia económica
Real-failure retry rate	Cumplimiento de la restricción dura
Retry precision	Adecuación de los reintentos
Local-fix success rate	Efectividad de las correcciones
Escalation rate	Trabajo derivado al agente
Human intervention rate	Dependencia de intervención humana
Resolution rate	Proporción de fallos efectivamente resueltos

#### Evaluacion de Compresion

El modelo frontera puede tener dos objetivos:

  1- Diagnosticar la causa del fallo y la decision
  2- Arreglar el fallo (escalate)

  el agente de IA no solo lee el log completo si no tambien el codigo asociado al pull request, ya sea el codebase completo o solo los cambios.


Experimento	Objetivo	Complejidad
A. Diagnóstico	Determinar si el contexto comprimido permite identificar la causa	Baja
B. Propuesta de corrección	Determinar si permite formular una solución adecuada	Media
C. Resolución efectiva	Determinar si permite modificar el código y resolver el fallo	Alta

#### Evaluacion end-to-end

La tabla principal generada por make eval debería integrar las métricas fundamentales de los componentes anteriores.

Una posible estructura sería:
Configuración	Macro-F1	€/100 fallos	Real retry rate	Escalados	p95	RAM	Compresión
Escalar siempre	—	120 €	0 %	100 %	—	—	0 %
Reglas	—	—	—	—	—	—	—
Local prompting	—	—	—	—	—	—	—
Local ajustado	—	—	—	—	—	—	—
Frontera	—	—	—	—	—	—	—

La configuración frontera representa una referencia diagnóstica, pero no es candidata para producción bajo la restricción de inferencia local.



# 4. Resultados y Discusion

# 5. Conclusiones


Pregunta	Motivo
¿Qué ahorro consideran suficiente para justificar el modelo local?	Criterio de éxito empresarial
¿Qué distribución de fallos esperan en sus repositorios?	Representatividad del dataset
¿Cómo verificamos que un local-fix habría resuelto un fallo histórico?	Validez de la función de coste
¿Debe medirse la capacidad del agente frontera para resolver fallos utilizando el resumen?	Evaluación de la compresión
¿Puede el agente recuperar el log completo si el resumen es insuficiente?	Seguridad y utilidad del preprocesamiento

Modelo de coste

| Acción        | Coste base                        | Penalización si la acción es incorrecta               |
| ------------- | --------------------------------- | ----------------------------------------------------- |
| `retry`       | 0,15 € (una ejecución de CI)      | +3,00 € si el fallo es real (`test`, `type`, `build`) |
| `local-fix`   | 0,15 € (una ejecución de CI)      | +1,00 € si la corrección no resuelve el fallo         |
| `escalate`    | 1,20 € (una ejecución del agente) | —                                                     |
| `needs-human` | 4,00 € (tiempo de una persona)    | —                                                     |


Existe, además, una anomalía en el modelo económico: un local-fix incorrecto cuesta 1,15 €, mientras que un escalate correcto cuesta 1,20 €.

Esto incentiva matemáticamente la selección de local-fix incluso cuando no resuelve el problema. No modificaría unilateralmente la función de coste oficial, pero sí documentaría esta anomalía y restringiría dicha acción a correcciones mecánicas justificadas.

existen al menos cuatro limitaciones en el modelo económico.
Limitación	Consecuencia
local-fix incorrecto cuesta menos que escalate	Incentiva correcciones injustificadas
retry incorrecto sobre lint o unknown no tiene penalización adicional	Incentiva reintentos potencialmente inútiles
needs-human es siempre más caro que escalate	No se representa el valor de la intervención humana
No se considera el coste de inferencia, entrenamiento o mantenimiento	El ahorro estimado no representa necesariamente el ahorro empresarial neto

Pregunta	Prioridad
¿Qué ahorro consideran suficiente para justificar la adopción del modelo local?	Alta
¿Qué distribución de fallos observan habitualmente en sus repositorios?	Alta
¿Qué operaciones mecánicas esperan que pueda representar local-fix?	Alta
¿Cómo esperan que se estime el éxito de local-fix sobre fallos históricos?	Alta
¿Debe evaluarse la capacidad del agente para resolver el fallo utilizando el resumen?	Alta
¿Puede el agente recuperar el log completo cuando el resumen sea insuficiente?	Alta

tres niveles de suficiencia:
- Suficiencia económica: el sistema reduce el coste respecto a escalar todos los fallos.
- Suficiencia tecnológica: el modelo local ofrece mejoras respecto a las reglas deterministas.
- Suficiencia empresarial: las mejoras justifican los costes de implementación, mantenimiento, entrenamiento y operación.

Los logs contienen una cantidad considerable de información redundante e irrelevante. Aunque, dependiendo del objetivo, puede resultar conveniente descartar determinados tipos de información, la mera eliminación de contenido redundante e irrelevante podría suponer una reducción muy significativa del número de tokens sin comprometer la información de interés.

El objetivo económico de ci-triage consiste en minimizar el coste esperado de la gestión de fallos de integración continua, sujeto a las restricciones de seguridad establecidas en el enunciado.

La estrategia de referencia consiste en el escalado sistemático de los fallos al modelo frontera, con un coste de 120 € por cada 100 fallos según el modelo de costes original.

Sin embargo, dicho modelo presenta determinadas ambigüedades. En particular, una corrección local incorrecta tiene un coste inferior al de un escalado correcto, determinados reintentos incorrectos no reciben penalización y el escalado de fallos que requieren intervención humana no contabiliza explícitamente el coste de dicha intervención.

Estas características pueden generar incentivos económicos incompatibles con los objetivos operativos del sistema.

Asimismo, se introduce una configuración oráculo, que selecciona la acción anotada para cada muestra. Esta configuración permite estimar el margen de mejora económica disponible en el dataset y contextualizar los resultados obtenidos por los distintos sistemas de diagnóstico.

La optimización económica estará subordinada a las restricciones operativas de la DecisionPolicy. Una acción no podrá seleccionarse exclusivamente por su menor coste esperado cuando existan evidencias insuficientes para justificarla o cuando incumpla las condiciones necesarias para su ejecución.

El escalado se considera la estrategia de abstención por defecto. Las intervenciones locales requieren evidencia positiva de su idoneidad, mientras que la intervención humana requiere evidencia de su necesidad.

Limitaciones principales
- Un local-fix incorrecto resulta más barato que un escalado correcto.
- Un retry incorrecto sobre lint, infra, flaky o unknown no recibe penalización.
- No se contabiliza el coste del escalado posterior cuando una intervención local fracasa.
- La acción de referencia (expected_action) no interviene en el cálculo económico.
- No se contabilizan los costes de inferencia, entrenamiento ni mantenimiento.

#### Reduccion de costes / Discusion

- Evitar 'escalate' innecesarios
- Reduccion de contexto en los logs

Eliminando la informacion redundante e irrelevante se reducen los costes y se evita reducir el signal to noise ratio dentro del contexto que procesan los modelos frontera


## Limitaciones

La distribución real de fallos de CI de 540 se desconoce. Esta ausencia limita la validez externa del estudio. Un sistema eficaz detectando lint tendrá escaso valor económico si esa clase es infrecuente en producción.

local-fix se propone para errores que no tienen una corrección mecánica conocida.
La clasificación como lint no demuestra que podamos corregirlo automáticamente.
Hace falta mas informacion sobre correcciones soportadas

Tenemos pocas muestras, por lo que existe un riesgo considerable de sobreajuste.

Primera: el margen económico disponible es reducido.

El 14,25 % del dataset presenta oportunidades de actuación local según las anotaciones. Esto limita considerablemente el ahorro alcanzable.

Segunda: la confianza del modelo neuronal no está calibrada.
El modelo local devuelve actualmente confidence=1.0

Tercera: evaluamos recomendaciones de actuación, no resoluciones efectivas.
La adecuación de retry y local-fix se estima mediante las anotaciones de referencia. No podemos garantizar que estas acciones resuelvan los fallos históricos.

No decidir retry dos veces para el mismo headSha. La política rechaza otro reintento si figura uno anterior para ese commit. Depende de que el consumidor envíe correctamente previousAttempts

Cada evidencia coincide literalmente con el log y su número de línea. El pipeline valida los índices y extrae el texto del log original.

Como máximo el 3 % de fallos reales termina en retry. No está acreditado para todas las configuraciones. -> Depende de la configuracion. Parametro de evaluacion


## Trabajo futuro

Ampliar la evaluacion a informacion resolutiva y contextual. Out of the scope of the current research work.

Considerar implementacion en Rust. Stronger types and improved speed. Se usa Python por facilidad y tiempo.

- Estudiar casos unknown mas profundamente. Validar manualmente las reclasificaciones.Revisar unknown con un profesor más potente y, sobre todo, ampliar la taxonomía.

Una arquitectura discriminativa con dos cabezas (Cause y Action) sería una alternativa experimental interesante.

- optimización de hiperparámetros en el fine-tuning

La confianza del modelo local siempre es 1.0. Estudiar como producir valores de confianza.

Separar datos de evaluacion (no test) para el fine-tuning en lugar de utilizar 3 epochs independientemente de lo que ocurra...

- **RQ2**	¿Cuánto contexto se puede eliminar sin perder evidencia **diagnóstica, contextual y resolutiva**?.

[ ] Ante fallo o demora, el cliente devuelve escalate y nunca bloquea. Parcial: el servidor devuelve escalate ante excepciones durante el diagnóstico, pero no hay un límite de tiempo de inferencia. El timeout HTTP de 10 segundos solo limita operaciones del socket.

