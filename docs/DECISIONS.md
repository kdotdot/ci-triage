La relación entre cause y action es tu decisión de diseño. Explícala en DECISIONS.md.

# Adquisicion del Dataset

## Descarga y verificacion de raw logs + metadatos de workflow de la api de GH

### 001-download_failed_raw_logs.py

### 002-audit-raw-dataset.py
Tres preguntas:
1. ¿Tenemos un dataset suficientemente diverso y fiable?
2. ¿Qué información podemos aprovechar para el etiquetado y la inferencia?

# Preprocesado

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

Fallo de una prueba automatizada provocado por un defecto en el comportamiento del sistema evaluado.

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

El fallo se encuentra en la infraestructura que ejecuta, aloja o proporciona recursos a la aplicación.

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

Test determinista incorrectamente implementado, sin defecto de producción: unknown, si aplicamos estrictamente las definiciones

Varios fallos independientes en un mismo job: Priorizar la causa cuya omisión supondría mayor riesgo