# 1. Introduccion

`ci-triage` es un sistema local de diagnóstico y clasificación de fallos de integración continua (CI), cuyo objetivo es reducir la dependencia de modelos frontera remotos y, consecuentemente, los costes asociados a su utilización.

La pregunta principal de investigación es la siguiente:

```
¿un modelo local, con algún tipo de ajuste, quita suficiente
trabajo al modelo frontera sin esconder fallos reales?
```

Determinados fallos de CI pueden, en principio, gestionarse localmente sin recurrir a un modelo frontera. Se distinguen cuatro posibles acciones:

- `retry`: Relanzar el workflow sin realizar modificaciones en el código. Aplicable principalmente a fallos transitorios.
- `local-fix`: Aplicar una corrección local mediante las herramientas y capacidades disponibles en el entorno de ejecución, como los mecanismos de autocorrección de los linters.
- `escalate`: delegar el análisis o la resolución del fallo a un modelo frontera cuando las capacidades locales resulten insuficientes.
- `needs-human`: requerir la intervención humana cuando la resolución del fallo dependa de decisiones, permisos, información o capacidades que excedan el ámbito de actuación autónoma del sistema.

Ademas, cuando la llamada al modelo frontera es necesaria (`escalate`), no es necesario mandar el log completo. Es posible mandar una version reducida con el objetivo de abaratar la consulta.

Incluso cuando resulta necesario recurrir a un modelo frontera (escalate), no es imprescindible transmitir el log completo. Es posible generar una representación reducida que preserve la información relevante y disminuya el coste de la consulta.

Por tanto, se identifican dos mecanismos complementarios de reducción de costes:

- **Reducción de la frecuencia de escalado**: disminuir el número de consultas al modelo frontera.

- **Reducción del contexto de escalado**: disminuir el número de tokens transmitidos en cada consulta.

Las preguntas de investigacion asociadas a la pregunta principal son las siguientes:

- **RQ1**	¿Qué proporción de los fallos de CI puede diagnosticarse correctamente y asignarse a una estrategia de actuación adecuada sin recurrir a un modelo frontera?

- **RQ2**	¿En qué medida puede reducirse el contexto de los logs sin comprometer la calidad del diagnóstico ni la identificación de fallos que requieren escalado?

<!-- Methodology overview -->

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

## Contexto y delimitación del problema

El ámbito de esta investigación se circunscribe al diagnóstico de fallos de integración continua y a la posterior toma de decisiones, excluyendo su resolución efectiva.

El objetivo de `ci-triage` no es corregir los fallos registrados en los logs de CI, sino identificar sus causas, determinar su naturaleza y seleccionar la estrategia de actuación más adecuada.

La resolución efectiva de un fallo constituye un problema de mayor alcance, que puede requerir información y capacidades adicionales a las proporcionadas por los logs: acceso al código fuente, contexto de la pull request, disponibilidad de herramientas de desarrollo, permisos de modificación y mecanismos de validación de las correcciones, entre otros.

### Compressor

Los logs de CI contienen información con distintos grados de utilidad para el diagnóstico. Una parte considerable de esta información puede ser redundante o irrelevante, por lo que su eliminación podría proporcionar una reducción significativa del número de tokens sin provocar una pérdida de información diagnóstica.

El objetivo del `Compressor` es minimizar el volumen de información transmitida, maximizando la preservación de aquella necesaria para realizar un diagnóstico correcto.

Dado el alcance de la investigación, la conservación de información resolutiva y contextual no se evaluará como un objetivo independiente. No obstante, dicha información deberá preservarse cuando contribuya directa o indirectamente al diagnóstico o a la correcta clasificación del fallo.

Por tanto, la compresión se evaluará atendiendo tanto a la reducción del número de tokens como a su impacto sobre el rendimiento diagnóstico.

### Diagnoser

El `Diagnoser` es responsable de interpretar la información proporcionada por el `Compressor`, identificar la causa del fallo y proponer una estrategia de actuación.

Su responsabilidad es fundamentalmente diagnóstica: determinar qué ha fallado, por qué ha fallado y qué tipo de intervención podría resultar apropiada, sin ejecutar dicha intervención.

La acción propuesta constituye una recomendación basada en el diagnóstico y no una garantía de que el fallo pueda resolverse mediante dicha acción.

### DecisionPolicy

La viabilidad de una acción no depende exclusivamente de la naturaleza del fallo, sino también de las capacidades y restricciones del entorno de ejecución.

Por ejemplo, un fallo de linting puede ser susceptible de una corrección automática y, sin embargo, requerir escalado si el sistema local carece de las herramientas o los permisos necesarios para aplicarla.

La `DecisionPolicy` es responsable de transformar la propuesta del `Diagnoser` en una decisión final, teniendo en cuenta las capacidades del entorno, las restricciones operativas y los criterios de escalado establecidos.

Esta separación permite distinguir entre la naturaleza del fallo y la viabilidad de su resolución local, evitando que el diagnóstico quede innecesariamente condicionado por una configuración específica del entorno de ejecución.

En consecuencia, el éxito de `ci-triage` no se medirá por su capacidad para resolver errores, sino por su creducir la dependencia de modelos frontera sin derivar fallos que requieren escalado hacia estrategias locales inadecuadas.
apacidad para diagnosticarlos correctamente, seleccionar acciones apropiadas y reducir la dependencia de modelos frontera sin derivar fallos que requieren escalado hacia estrategias locales inadecuadas.

# 2. Metodología

Tenemos que determinar experimentalmente cuál es el sistema de menor complejidad capaz de reducir el coste del triage de CI sin incumplir las restricciones operativas y de seguridad. No simplemente entrenar un modelo local para clasificar logs de CI. La complejidad debe estar justificada por el valor incremental que aporta.

La incorporación de mecanismos adicionales de compresión, inferencia neuronal o ajuste supervisado deberá justificarse mediante el valor incremental que aporten respecto a alternativas más simples.

## Hipotesis

H1 — Es posible alcanzar una mediana de reducción relativa de tokens por log de al menos el 90 %, con una pérdida absoluta de Macro-F1 en la clasificación de causas no superior a 0,05

H2 — Un sistema basado exclusivamente en reglas deterministas reduce el coste esperado respecto al escalado sistemático*.

H3 — Un modelo local con prompting reduce el coste esperado extendido respecto al sistema basado exclusivamente en reglas deterministas*.

H4 — Ajuste supervisado: El ajuste supervisado del modelo local reduce el coste esperado extendido respecto al mismo modelo sin ajustar, manteniendo constantes las restantes condiciones experimentales*.

\* y manteniendo la tasa de reintentos sobre fallos reales dentro del límite del 3 %

## Adquisición de datos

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
