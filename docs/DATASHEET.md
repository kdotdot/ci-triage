# DATASHEET — failed_gh_ci

## Origen y composición

Dataset de logs públicos de GitHub Actions para entrenar y evaluar sistemas de diagnóstico de fallos de CI y selección de acciones de triage. Cada muestra corresponde a un job fallido de un run distinto dentro de su repositorio. Los logs se conservan sin compresión diagnóstica, con sus metadatos y anotaciones.

| Indicador | Dataset final |
|---|---:|
| Logs | 386 |
| Repositorios open source | 10 |
| Ecosistemas | TypeScript/JavaScript, Python, Rust (entre otros) |
| Etiquetas revisadas manualmente | 128 (33,2 %) |
| Líneas de log (mediana / máximo) | 628,5 / 28.931 |
<!-- | Familias diagnósticas estimadas | 324 | -->
<!-- | Tamaño de los logs | 94,1 MB | -->
<!-- | Periodo de creación de las ejecuciones (UTC) | 08/09/2026–07/12/2026 | -->

Se cumplen los mínimos del enunciado: 300 logs, cinco repositorios, dos ecosistemas (incluido TypeScript) y 100 anotaciones revisadas por el autor.

| Repositorio | Ecosistema de referencia | Total | TRAIN | EVAL |
|---|---|---:|---:|---:|
| [BurntSushi/ripgrep](https://github.com/BurntSushi/ripgrep) | Rust | 25 | 18 | 7 |
| [pnpm/pnpm](https://github.com/pnpm/pnpm) | TypeScript/JavaScript | 57 | 43 | 14 |
| [tinygrad/tinygrad](https://github.com/tinygrad/tinygrad) | Python | 63 | 47 | 16 |
| [pytorch/pytorch](https://github.com/pytorch/pytorch) | Python/C++ | 39 | 31 | 8 |
| [vitejs/vite](https://github.com/vitejs/vite) | TypeScript | 87 | 65 | 22 |
| [papra-hq/papra](https://github.com/papra-hq/papra) | TypeScript | 93 | 69 | 24 |
| [excalidraw/excalidraw](https://github.com/excalidraw/excalidraw) | TypeScript | 5 | 4 | 1 |
| [invoiceninja/web](https://github.com/invoiceninja/web) | TypeScript | 6 | 4 | 2 |
| [documenso/documenso](https://github.com/documenso/documenso) | TypeScript | 8 | 6 | 2 |
| [actualbudget/actual](https://github.com/actualbudget/actual) | TypeScript/JavaScript | 3 | 2 | 1 |
| **Total** | | **386** | **289** | **97** |

Los ecosistemas son orientativos: los repositorios pueden utilizar varios lenguajes y herramientas.

## Etiquetado



### Flaky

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

### Lint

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

### Type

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

### Test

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

### Build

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

### Infra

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

### Unknown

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

Anotación a partir del log original numerado y de los metadatos de GitHub Actions, mediante un modelo profesor (OpenRouter) y anotación/revisión humana. Cada registro contiene `cause`, `action`, `rootCause` (descripción o `null`) y `evidenceLines` (hasta 20 números de línea originales). La procedencia y el estado de revisión se conservan en la anotación individual.

| Causa | Criterio | Total | TRAIN | EVAL |
|---|---|---:|---:|---:|
| `build` | Construcción, dependencias o configuración | 67 | 50 | 17 |
| `flaky` | Inestabilidad de una prueba | 8 | 6 | 2 |
| `infra` | Infraestructura o servicio externo; incluye conflictos de merge por convención | 45 | 33 | 12 |
| `lint` | Incumplimiento de reglas de análisis estático o formato | 27 | 20 | 7 |
| `test` | Defecto funcional del software o de la prueba | 79 | 60 | 19 |
| `type` | Violación del sistema de tipos | 57 | 43 | 14 |
| `unknown` | Evidencia insuficiente para determinar la causa | 103 | 77 | 26 |

![Distribución por causa](../data/figures/causes.png)

| Acción | Criterio | Total | TRAIN | EVAL |
|---|---|---:|---:|---:|
| `escalate` | Derivar al agente frontera | 328 | 246 | 82 |
| `retry` | Fallo recuperable (`infra` o `flaky`) | 35 | 26 | 9 |
| `local-fix` | Corrección mecánica segura de `lint` | 20 | 15 | 5 |
| `needs-human` | Intervención humana necesaria | 3 | 2 | 1 |

![Distribución por acción](../data/figures/actions.png)

Las etiquetas de acción son recomendaciones de referencia, no resultados de intervenciones ejecutadas. `retry` puede requerir una espera. La política completa y sus restricciones se documentan en `DECISIONS.md`.

## Particiones y calidad

| Estado | Total | TRAIN | EVAL |
|---|---:|---:|---:|
| `verified` | 115 | 85 | 30 |
| `corrected` | 13 | 11 | 2 |
| `unreviewed` | 258 | 193 | 65 |
| **Total** | **386** | **289 (74,87 %)** | **97 (25,13 %)** |

TRAIN y EVAL contienen 191 y 77 componentes indivisibles, respectivamente. Las relaciones de identidad y similitud detectadas no cruzan particiones. Todas las causas y acciones están representadas en ambos splits. EVAL se reserva para la evaluación final.

## Limitaciones

- Muestra no representativa de una empresa concreta: adquisición dirigida de `lint` y `flaky`, curación de redundancia y distribución desigual por repositorio.
- Solo 128 anotaciones han sido revisadas manualmente. `unknown` refleja incertidumbre diagnóstica; `flaky` y `needs-human` tienen pocos ejemplos. La resolución efectiva no se ha verificado mediante ejecución de las acciones.
- La similitud léxica no garantiza equivalencia causal. No se agrupa por PR y pueden quedar fallos equivalentes no detectados. La exposición de muestras durante el desarrollo anterior al split no se comprobó automáticamente.
- Los metadatos retrospectivos (p. ej., resultados de intentos posteriores) se reservan al etiquetado/auditoría, no a la inferencia. Las anotaciones y familias tampoco son entradas de inferencia.
- EVAL contiene 50 fallos `test`, `type` o `build`, de los cuales 18 están revisados manualmente. Incluso con cero reintentos incorrectos, el límite superior unilateral al 95 % sería 5,82 %, bajo el supuesto de observaciones independientes; no permite certificar una tasa poblacional inferior al 3 %.

## Generación del dataset

Desde la raíz del proyecto. Los comandos de descarga reproducen la estrategia de adquisición; no garantizan recuperar exactamente los mismos logs, por las ventanas temporales móviles, retención de GitHub y disponibilidad de la API. Para reproducir el conjunto exacto se necesitan los datos originales y las anotaciones vigentes.

```bash
export DATASETS_DIR="$HOME/Datasets"
export GITHUB_TOKEN="$(gh auth token)"
# Configurar OPENROUTER_API_KEY de forma segura antes del etiquetado.

# Adquisición general
for repo in BurntSushi/ripgrep pnpm/pnpm tinygrad/tinygrad pytorch/pytorch vitejs/vite papra-hq/papra; do
    python data/001-download_failed_raw_logs.py "$repo" 200 --days 360 --windows 12
done

# Adquisición dirigida
python data/001-download_failed_raw_logs.py excalidraw/excalidraw 200 --lint --workflow lint.yml --max-per-run 1 --days 90 --windows 6
python data/001-download_failed_raw_logs.py invoiceninja/web 200 --lint --workflow analyse.yml --max-per-run 1 --days 90 --windows 6
python data/001-download_failed_raw_logs.py documenso/documenso 50 --flaky --max-per-run 1 --days 90 --windows 6
python data/001-download_failed_raw_logs.py actualbudget/actual 50 --flaky --max-per-run 1 --days 90 --windows 6

# Auditoría, etiquetado y revisión humana
python data/002-audit-raw-dataset.py
python data/003-openrouter-label-dataset.py --limit 0
python data/manual_labeler.py
python data/label_verifier.py

# Curación y split
python data/004-curate-dataset.py --analyze-only
# Revisar las discrepancias detectadas antes de materializar.
python data/004-curate-dataset.py --materialize
python data/005-split-dataset.py
```

La revisión humana es interactiva y necesaria para reproducir las etiquetas finales. El dataset materializado queda en `$DATASETS_DIR/failed_gh_ci`, con `logs/`, `annotations/`, `manifest.jsonl`, `teacher-metadata.jsonl`, `families.jsonl`, `pair-scores.jsonl`, informes de curación y `splits/`. Los manifiestos de TRAIN/EVAL referencian los mismos archivos; no duplican logs.

Las estadísticas y gráficos proceden de `curation-audit.json` y `splits/split-audit.json`. Para regenerar los gráficos (requiere Matplotlib):

```bash
python data/plot_datasheet.py
```
