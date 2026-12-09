# Interpretacion del enunciado


La pregunta central de la prueba es esta: 

**RQ:**
```
¿un modelo local, con algún tipo de ajuste, quita suficiente trabajo al modelo frontera sin esconder fallos reales?
```

**un modelo local, con algún tipo de ajuste:** ci-triage

**suficiente**: Que se considera _suficiente_?

**sin esconder fallos reales**: 3% hard limit

```
**Restricción dura:** como máximo el 3 % de los fallos reales (`test`, `type`, `build`) termina en `retry`.
```

La restricción dura incluye test, type y build; no incluye infra, flaky, lint ni unknown, y se aplica a retry, no a local-fix. Esto no implica que las demás categorías sean inocuas.

RQ extras (mias):

Research Question
RQ1	¿Qué proporción de los fallos de CI puede resolverse sin recurrir a un agente frontera?
RQ2	¿En qué medida puede reducirse un log sin perder información diagnóstica (y resolutiva)?
RQ3	¿Son suficientes las reglas deterministas para clasificar los fallos y seleccionar acciones económicamente eficientes?
RQ4	¿Qué valor incremental aporta un modelo local frente a las reglas deterministas?
RQ5	¿Qué valor incremental aporta el ajuste frente al mismo modelo con prompting?
RQ6	¿Qué configuración minimiza el coste esperado cumpliendo las restricciones de seguridad, latencia y memoria?

## Interpretaciones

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

## Problemas principales:

Tenemos que determinar experimentalmente cuál es el sistema de menor complejidad capaz de reducir el coste del triage de CI sin incumplir las restricciones operativas y de seguridad. No simplemente entrenar un modelo local para clasificar logs de CI. La complejidad debe estar justificada por el valor incremental que aporta.

### Diagnóstico: Identificar la causa de un fallo

Problema de clasificacion

#### Clasificador determinista

#### Clasificadores neuronales

##### Modelo local sin ajuste

##### Model local con ajuste

##### Modelo frontera

### Decisión: Seleccionar la acción adecuada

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

#### Local fix capabilities

local-fix no debería ser una acción abstracta. Su viabilidad depende de las capacidades reales del sistema consumidor.

Aplicar Prettier, Aplicar Ruff format, Aplicar ESLint --fix...

hay una ambigüedad: ¿cómo sabe el consumidor qué operación debe realizar cuando recibe local-fix?

### Compresión de contexto: Extraer información relevante del log
Informacion diagnostica vs informacion resolutiva. Un preprocesador que conserva únicamente la información diagnóstica puede resultar excelente para el clasificador local, pero insuficiente para el agente encargado de corregir el código. Tambien se podria categorizar el resto informacion como Contextual (Versión del compilador..), Redundante(Mensajes duplicados) o irrelevante (Progreso de una descarga exitosa).

Dentro de los logs existe MUCHA informacion redundante e irrelevante. Dependiendo del objetivo se debera eliminar la informacion diagnostica y contextual o no. Pero podria existir una reduccion de tokens MUY significativa simplemente eliminando la informacion redundante o irrelevante.

El pre-procesador debe reducir la cantidad de ruido (lineas que no aportan informacion) sin perder informacion diagnostica (y resolutiva) sobre la causa del problema. Es necesario que conserve la trazabilidad del log original.

Dado que los logs pueden alcanzar varios MB y existen restricciones estrictas de memoria y latencia, se introduce un preprocesador para reducir el contexto de entrada. Esta decisión busca hacer viable la inferencia local sin recurrir a técnicas de procesamiento más complejas, como el procesamiento por fragmentos o la extracción incremental.

Preguntas asociadas:
  - Puede el pre-procesador identificar causas sin necesidad de utilizar un modelo de lenguaje? En otras palabras, puede comportarse como Clasificador Determinista?
  - Hasta que punto se puede reducir la cantidad de tokens que se envian al modelo frontera sin perder la efectividad de este?

## Problemas asociados
### Adquisición de datos

#### Representatividad y adquisición dirigida

No conocemos la distribución real de fallos de CI de la empresa. Esta ausencia limita la validez externa del estudio: un sistema eficaz detectando lint tendrá escaso valor económico si esa clase es infrecuente en producción. El objetivo no es construir un clasificador académico equilibrado, sino evaluar un sistema económicamente útil para una población cuya distribución se desconoce.

Se descargan logs públicos de GitHub Actions y metadatos de jobs, workflows e intentos mediante la API. La adquisición general solicita hasta 200 logs por repositorio en 12 ventanas de 360 días en total; el auditor selecciona como máximo un job-log por repo/run. Se conservan el log original, su SHA-256 y su identidad, para asegurar trazabilidad y evitar que los runs con muchas variantes de un job dominen el conjunto.

La primera adquisición reveló cuatro problemas: solo 8 muestras flaky, 24 lint (18 local-fix), 2 needs-human y numerosos fallos reiterados (conflictos de merge de PyTorch, incompatibilidades de versión de API de Azurite en Papra y otros errores recurrentes, incluido el caso de Blackrock anotado durante la exploración). Son observaciones de una fase inicial, no las cifras finales.

Se amplió `001-download_failed_raw_logs.py` para buscar candidatos de lint y flaky. Excalidraw e Invoice Ninja se seleccionaron por sus comprobaciones explícitas de lint; Documenso y Actual Budget por sus pruebas E2E con Playwright. También se exploró [Runtipi](https://github.com/runtipi/runtipi), de TypeScript, sin muestras en el conjunto final. Se priorizó el recall de adquisición: el filtro lint admite nombres de workflows/jobs/steps explícitos y operaciones genéricas como build/check/validate; flaky busca un step de pruebas fallido que pasa en otro intento del mismo job y SHA. Son candidatos, no etiquetas. La baja frecuencia observada de candidatos lint motivó este sobremuestreo deliberado, pero no permite estimar su frecuencia en producción.

#### Etiquetado y revisión

Se etiqueta antes de dividir TRAIN/EVAL, sobre el log original numerado y la proyección diagnóstica de metadatos de 002. Así no se modifica la distribución de referencia después de crear las particiones. El límite `--max-input-bytes 1000000` del profesor remoto controla el tamaño del input (no el número de tokens ni exactamente el tamaño del log): las muestras omitidas por tamaño pueden anotarse manualmente, sin truncar el log para el profesor remoto. El etiquetador manual y el verificador conservan los mismos criterios de referencia y registran el estado de revisión. Se mantienen los campos de procedencia del profesor, cuando corresponde.

La causa se distingue de la manifestación y de la acción. El historial posterior solo puede corroborar el diagnóstico; un éxito posterior no demuestra por sí solo flaky. Por ejemplo, el agotamiento de la cuota de GitHub es infra y puede justificar retry diferido hasta el restablecimiento de la cuota, no un reintento inmediato. No se autoriza retry de forma automática para fallos deterministas. Las etiquetas no autorizan la ejecución real de acciones.

#### Curación (004)

Objetivos: eliminar redundancia diagnóstica, conservar diversidad de mecanismos, mejorar la representación relativa de las clases minoritarias, reducir la sobrerrepresentación por repositorio y mantener los requisitos mínimos del enunciado. No se imponen cuotas por causa o repositorio ni se generan ejemplos sintéticos.

La curación utiliza `rootCause` y las líneas originales referidas en `evidenceLines`, sin depender del preprocesador de inferencia. Se comparan muestras del mismo repositorio y causa con Jaccard sobre tokens normalizados; peso 0,50 para cada señal, umbral general 0,60. Si solo existe una señal compartida, se usa su similitud con umbral mínimo 0,85; sin señal común no hay relación. Se normalizan elementos variables no diagnósticos (timestamps, identificadores de petición, duración de cierre de acciones, etc.) y se descartan mensajes genéricos de terminación, incluido `exit N`. Complete-linkage evita fusionar por mera transitividad. La equivalencia obtenida es una hipótesis léxica, no una identidad semántica verificada.

Se realizaron varias iteraciones de `--analyze-only`, revisión dirigida de discrepancias y análisis de sensibilidad antes de `--materialize`. En la auditoría definitiva, a umbral 0,60, los límites de 1, 2 y 3 muestras por familia permitían conservar 324, 386 y 419 muestras y hasta 111, 128 y 136 anotaciones humanas, respectivamente. Se eligió 2 como compromiso entre diversidad de manifestaciones y reducción de redundancia. La selección preserva representantes de todas las familias, maximiza la cobertura de acciones y después las anotaciones verificadas/corregidas; empates reproducibles con semilla 42. Si no se cumplen los mínimos se advierte, sin relajar el límite. De 631 muestras auditadas, 61 no anotadas se excluyeron y 184 se retiraron por límite de familia (32,3 % de las 570 anotadas).

Se materializa un dataset independiente en `$DATASETS_DIR/failed_gh_ci`: únicamente logs seleccionados, anotaciones vigentes y metadatos necesarios, sin las propuestas originales del profesor ni las respuestas históricas completas de la API. Se preservan bytes, hashes, IDs y numeración original. Los archivos raw permanecen intactos. Se conservan las familias y similitudes entre muestras seleccionadas para el split. No se crean versiones históricas ni se sobrescribe un dataset materializado existente.

#### Split (005)

Se divide el dataset curado, sin descartar ni copiar nuevamente muestras, en TRAIN/EVAL 75/25 (semilla 42, sin DEV). Son restricciones duras la indivisibilidad de componentes conexos de identidad de job/run/commit, grupos existentes, igualdad de hashes raw/normalizado, familias diagnósticas y pares conservados que superan su umbral de curación (84 enlaces entre familias en el dataset final). Se reutiliza la similitud de curación; no se calcula otra similitud aproximada. No se conserva la agrupación por PR del split antiguo, porque las asociaciones PR no están disponibles en el manifiesto curado y se elimina la dependencia de raw.

La asignación heurística minimiza desviaciones normalizadas respecto al objetivo con pesos: total 4, causa/acción 3, causa 2, acción 2, repositorio 1 y revisión humana 1; penalización por ausencia de categorías 1. Estas proporciones son objetivos blandos. No se rompen componentes para forzar cuotas. El resultado tiene 268 componentes y no hay cruces de relaciones detectadas. Se congelan los manifiestos para evitar cambios tras observar resultados de evaluación. La selección de configuraciones y patrones debe realizarse exclusivamente en TRAIN, por ejemplo mediante validación cruzada por grupos.

El split admite `--protected-train-ids` para mantener en TRAIN las muestras ya utilizadas para ajustar componentes, junto con sus grupos. En la ejecución registrada no se suministró ese archivo: la exposición previa no se ha verificado automáticamente y debe comprobarse antes de considerar EVAL independiente del desarrollo. No se garantiza independencia causal, temporal ni entre repositorios; la agrupación compara similitudes solo dentro de repo/causa y entre muestras conservadas.

La restricción del 3 % se mide sobre los fallos de referencia test/type/build. EVAL tiene 50, de los que 18 se han revisado manualmente: incluso con cero falsos retries, el límite unilateral al 95 % sería 5,82 % bajo independencia Bernoulli. La evaluación empírica es posible, pero no permite certificar una tasa poblacional menor al 3 %. Harían falta al menos 99 observaciones independientes sin errores para ese objetivo estadístico. No se modifica la proporción solo para imponer un requisito de confianza que el enunciado no exige.

El dataset final, su distribución y los comandos de generación se describen en `data/DATASHEET.md`; las auditorías completas se conservan en el directorio materializado.

### Integración
### Evaluación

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

### Comunicación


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


#### Reduccion de costes

- Evitar 'escalate' innecesarios
- Reduccion de contexto en los logs

## Hipotesis

ID	Hipótesis
H1	Una proporción de los fallos de CI admite acciones automáticas que evitan la intervención del agente frontera.
H2	Es posible reducir sustancialmente el contexto sin degradar significativamente la capacidad diagnóstica.
H3	Las reglas deterministas son suficientes para identificar determinadas clases de fallos y seleccionar acciones eficientes.
H4	Un modelo local preentrenado aporta valor incremental respecto a las reglas deterministas.
H5	El ajuste del modelo local mejora su rendimiento operacional respecto al modelo sin ajustar.
H6	Existe al menos una configuración de triage que reduce el coste respecto al escalado sistemático y cumple las restricciones establecidas.

# 
#
#
#
#
#
#
#
#
#
#
#












La relación entre cause y action es tu decisión de diseño. Explícala en DECISIONS.md.

# Adquisicion del Dataset

## Descarga y verificacion de raw logs + metadatos de workflow de la api de GH

### 001-download_failed_raw_logs.py

### 002-audit-raw-dataset.py
Tres preguntas:
1. ¿Tenemos un dataset suficientemente diverso y fiable?
2. ¿Qué información podemos aprovechar para el etiquetado y la inferencia?

# Preprocesado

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


# Tests
TODO

# Causas (labels)

7 categorias. Se distinguen 3 conceptos:

- Causa raíz: Qué origina el fallo.
- Manifestación: Cómo aparece el fallo en el log.
- Reproducibilidad: Si el fallo ocurre siempre o solamente bajo determinadas condiciones.


Es dificil determinar la diferencia entre build, test e infra. Por ejemplo este caso:

```
578
2026-12-01T09:49:16.6333978Z [31m⎯⎯⎯⎯⎯⎯⎯[39m[1m[41m Failed Tests 1 [49m[22m[31m⎯⎯⎯⎯⎯⎯⎯[39m
579
2026-12-01T09:49:16.6334409Z 
580
2026-12-01T09:49:16.6335921Z [41m[1m FAIL [22m[49m [30m[42m serve-bundled [49m[39m playground/hmr/__tests__/hmr.spec.ts[2m > [22macceptExports[2m > [22mindiscriminate imports: import *[2m > [22mdynamic import(...)[2m > [22maccepts itself if all its exports are accepted
581
2026-12-01T09:49:16.6337451Z [31m[1mError[22m: Timeout waiting for browser logs. Waiting for: /hot updated/[39m
```

El test falla por "Timeout waiting for browser logs.." Seria test o infra?
ChatGPT lo marca como "unknown.." Yo creo que seria mas correcto asignar test o infra. Es abstracto..

Por convención del dataset, los conflictos de merge explícitos que bloquean checkout/merge se clasifican como infra; escalate o needs-human según la intervención necesaria, no retry por defecto.

Muchos ejemplos en pnpm/pnpm unknown. Unknown root cause. /usr/bin/bash -e {0} exits with code 1. Posible overfit.

20 ejemplos train. Ni 1 lint. 
Sospecho que los errores de lint no suelen ocurrir porque los detecta el IDE.

TODO: Buscar un repositorio typescript mas pekenio..

## Local fix capabilities (solo ejecución real, no anotación)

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

## Flaky 

Un fallo producido por un comportamiento inestable en la ejecución de una prueba, en el que el mismo código puede generar resultados diferentes bajo condiciones aparentemente equivalentes, sin evidencia suficiente de un defecto en el código de producción.

Generalmente está asociado a supuestos incorrectos del test sobre el tiempo, el orden de ejecución, la aleatoriedad o el estado del entorno.

<!-- Criterios de inclusión:
- Dependencia de valores aleatorios.
- Dependencia del orden de ejecución de los tests.
- Aislamiento insuficiente entre pruebas.
- Esperas temporales arbitrarias.
- Dependencia de estados compartidos entre tests.
- Supuestos no deterministas sobre el entorno.
- Tests que alternan entre éxito y fallo sin modificaciones del código. -->

```typescript
test("random number is greater than 0.5", () => {
    const value = Math.random();

    expect(value).toBeGreaterThan(0.5);
});
```

Log:
```
# Primer intento
FAIL random.test.ts
AssertionError: expected 0.23 to be greater than 0.5

# Segundo intento
PASS random.test.ts
Tests: 1 passed
```

<!-- Criterios de exclusión:
- Una condición de carrera identificada en el código de producción.
- Una caída temporal de un servicio externo.
- Un test que ha fallado una sola vez sin evidencia adicional de inestabilidad.
- Un timeout cuyo origen se desconoce.
- Cualquier fallo simplemente porque el siguiente intento sea exitoso. -->

**Acción habitual:** **retry(?)**, si hay suficiente evidencia y no se ha reintentado previamente.

## Lint

Fallo provocado por el incumplimiento de reglas de formato, estilo, convenciones o restricciones estáticas impuestas por las herramientas de análisis del proyecto.

El fallo no requiere ejecutar funcionalmente el código. Se produce porque el código fuente incumple una regla configurada.

<!-- Criterios de inclusión:
- Formato incorrecto.
- Imports desordenados.
- Variables no utilizadas detectadas por un linter.
- Convenciones de nomenclatura.
- Reglas de ESLint, Ruff, Prettier, Black, Clippy, etc.
- Restricciones estáticas sobre patrones de programación. -->

``` typescript
const unused = 42;
console.log("Hello world");
```

Log:
```
src/index.ts
  1:7  error  'unused' is assigned a value
              but never used  no-unused-vars

1 problem (1 error, 0 warnings)
```

<!-- Criterios de exclusión
- Fallo al instalar ESLint: build o infra.
- Error del propio linter causado por una dependencia incompatible: build.
- Incompatibilidad entre tipos detectada por TypeScript: type.
- Fallo funcional durante la ejecución de un test: test. -->

**Acción habitual:** **local-fix** si existe una corrección mecánica segura; en caso contrario, **escalate**

## Type

Fallo producido porque el código incumple las restricciones del sistema de tipos de un lenguaje, detectado por un compilador o una herramienta de comprobación estática.

Se incluyen incompatibilidades entre tipos, argumentos incorrectos, restricciones genéricas, propiedades inexistentes y otras violaciones de las garantías estáticas del lenguaje.

<!-- Criterios de inclusión:
- Asignaciones entre tipos incompatibles.
- Argumentos de función incorrectos.
- Valores potencialmente nulos.
- Propiedades inexistentes en un tipo.
- Incumplimiento de interfaces.
- Restricciones genéricas incompatibles.
- Errores de comprobación estática en TypeScript, mypy, Pyright, Rust, Java, etc. -->

```typescript
function add(a: number, b: number): number {
    return a + b;
}

add("10", 20);
```

Log:
```
src/index.ts(5,5): error TS2345:
Argument of type 'string' is not assignable
to parameter of type 'number'.
```

Si mypy detecta el problema antes de ejecutar el programa, sería type.

Si un test ejecuta ese código y obtiene una excepción TypeError, sería test, siempre que el origen sea un defecto del código de producción.

<!-- Criterios de exclusión
- Error sintáctico que impide analizar el código: build.
- Fallo al resolver una dependencia: build, salvo que el problema sea específicamente de declaraciones de tipos.
- Excepción TypeError durante la ejecución: no necesariamente type.
- Error de estilo detectado mediante ESLint: lint. -->

**Acción habitual:** **escalate**

## Test

Fallo de una prueba automatizada provocado por un defecto funcional del sistema evaluado o del propio código de prueba (por ejemplo, una aserción incorrecta).

El programa no cumple el comportamiento esperado, sus invariantes o sus requisitos funcionales.

<!-- Criterios de inclusión:
- Resultados incorrectos.
- Aserciones incumplidas.
- Excepciones inesperadas durante los tests.
- Errores algorítmicos.
- Regresiones funcionales.
- Corrupción de estado.
- Condiciones de carrera en producción.
- Incumplimiento de invariantes.
- Defectos de integración entre componentes. -->

```typescript
export function sum(a: number, b: number): number {
    return a - b;
}

test("sum adds two numbers", () => {
    expect(sum(2, 3)).toBe(5);
});
```

Log:
```
FAIL sum.test.ts

AssertionError: expected -1 to be 5

Expected: 5
Received: -1
```

<!-- Criterios de exclusión
- Prueba inestable por un defecto en el propio test: flaky.
- Fallo en la instalación de dependencias antes de ejecutar las pruebas: build.
- Caída de un servicio de CI: infra.
- Fallo de una prueba cuyo origen no puede determinarse: potencialmente unknown. -->

**Acción habitual:** **escalate**

## Build

Fallo producido durante la resolución de dependencias, preparación, compilación, transformación, enlace o empaquetado del software.

El sistema no puede construirse o prepararse correctamente debido a un problema del código fuente, sus dependencias o su configuración de construcción.

<!-- Criterios de inclusión:
- Dependencias incompatibles.
- Dependencias inexistentes.
- Lockfiles inconsistentes.
- Errores sintácticos durante la compilación.
- Errores de enlazado.
- Configuración incorrecta de webpack, Vite, Maven, Cargo, etc.
- Fallos de empaquetado.
- Errores de construcción de imágenes Docker.
- Archivos necesarios que no existen.
- Fallos de generación de código. -->

```typescript
import { parse } from "./nonexistent-module";

console.log(parse("example"));
```

Log:
```
[vite] Build failed

Could not resolve "./nonexistent-module"
from "src/index.ts"

Error during build
```

<!-- Criterios de exclusión
- Error específicamente relacionado con el sistema de tipos: type.
- Registro de npm temporalmente inaccesible: infra.
- Fallo funcional en un test: test.
- Incumplimiento de formato: lint. -->

**Acción habitual**: **escalate**.

## Infra

Fallo provocado por problemas del entorno de ejecución del CI o de servicios externos necesarios para completar el trabajo, sin evidencia suficiente de que su origen sea un defecto del proyecto.

El fallo se encuentra en la infraestructura que ejecuta, aloja o proporciona recursos a la aplicación. Por convención, también se incluyen conflictos de merge explícitos que bloquean checkout/merge.

<!-- Criterios de inclusión:
- Desconexión del runner.
- Fallos de red.
- Problemas de DNS.
- Servicios externos temporalmente inaccesibles.
- Cuotas agotadas.
- Limitaciones de peticiones.
- Falta de espacio en disco del runner.
- Agotamiento de recursos atribuible al entorno.
- Fallos internos de GitHub Actions.
- Problemas de disponibilidad del registro de dependencias. -->

```yaml
jobs:
  build:
    runs-on: ubuntu-latest

    steps:
      - uses: actions/checkout@v4

      - run: npm ci

      - run: npm run build
```

Log:
```
npm ERR! code E503

npm ERR! 503 Service Unavailable

GET https://registry.npmjs.org/typescript
```

Otro intento podría completarse correctamente sin cambios en el código.

<!-- Criterios de exclusión
- Dependencia inexistente o versión incorrecta: build.
- Consumo excesivo de memoria provocado por una fuga en la aplicación: test o build, dependiendo del contexto.
- Deadlock provocado por el código: test.
- Configuración incorrecta del workflow que provoca el fallo: generalmente build.
- Test que depende de una espera temporal arbitraria: flaky. -->

El agotamiento de recursos y los timeouts merecen especial atención porque pueden tener causas tanto internas como externas.

**Acción habitual:** **retry** si el problema parece transitorio; **escalate** o **needs-human** si es persistente o requiere intervención externa.

## Unknown

Categoría utilizada cuando la información disponible es insuficiente, contradictoria o demasiado ambigua para establecer una causa con garantías razonables.

A diferencia de las anteriores, unknown no representa una causa raíz concreta, sino un estado de incertidumbre epistemológica.

<!-- Criterios de inclusión:
- Logs incompletos.
- Logs truncados.
- Mensajes de error genéricos.
- Ausencia de contexto diagnóstico.
- Varias causas igualmente plausibles.
- Fallos cuyo mecanismo no puede identificarse.
- Fallos que no encajan claramente en la taxonomía. -->

```yaml
steps:
  - name: Run internal checks
    run: ./scripts/check.sh
```

Log:
```
Run ./scripts/check.sh

Starting checks...

Something went wrong.

##[error]Process completed with exit code 1.
```
No sabemos qué ejecuta internamente el script ni por qué ha terminado incorrectamente.

Podría tratarse de flaky, lint, type, test, build o infra.

**Acción habitual:** **escalate**.

# Decisiones de diseño

Defecto intermitente en producción: test, no flaky

Test determinista incorrectamente implementado, sin defecto de producción: test si se establece un defecto funcional del test; unknown si no se puede distinguir la causa. Esta extensión de la definición del enunciado evita etiquetar como flaky los errores deterministas de pruebas.

Varios fallos independientes en un mismo job: Priorizar la causa cuya omisión supondría mayor riesgo

## Pipeline y política de referencia v4

- 001 conserva logs y metadatos de todos los intentos; 002 selecciona como máximo un job-log por repo/run y genera el manifiesto y la proyección diagnóstica `teacher-metadata.jsonl`.
- 003 etiqueta el manifiesto global, 004 cura y materializa el dataset y 005 divide TRAIN/EVAL después del etiquetado y la curación. Véase «Adquisición de datos» para los criterios actuales de agrupamiento y estratificación. La selección de configuraciones se realiza en TRAIN.
- Los profesores local y OpenRouter reciben la misma proyección congelada de 002, con el log original numerado por LF (CRLF cuenta como una línea), `logCoverage` explícito y un mismo prompt de referencia (política v4; comprobar el nombre y la versión efectivos en `promptVersion`). El profesor local puede optar por extractos explícitos; el remoto omite logs excesivos, sin truncarlos. La auditoría de tokens usa la plantilla Qwen, no estima exactamente tokens de OpenRouter.
- El etiquetador manual utiliza la misma taxonomía y elegibilidad. Los registros IA son unreviewed; los manuales verified. Las anotaciones vigentes se conservan con su procedencia y estado; se revisan antes de materializar y dividir. No reasignar EVAL para ajustar la política.
