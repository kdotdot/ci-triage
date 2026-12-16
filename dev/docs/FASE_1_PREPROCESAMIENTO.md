# Fase 1 — Dataset y preprocesamiento de logs de CI

## Objetivo

Construir un dataset reproducible de fallos reales de GitHub Actions y un preprocesador determinista basado en RTK que reduzca el contexto de entrada del futuro modelo local sin perder información diagnóstica ni la trazabilidad literal de las evidencias.

La fase se divide en **1A: preprocesamiento y validación técnica** y **1B: anotación y preparación del dataset**. La prioridad actual es completar la fase 1A antes del etiquetado masivo.

## Fase 1A — Preprocesamiento

### 1A.1. Recolección y auditoría del dataset

**Estado:** script de recolección desarrollado y lanzado; resultados pendientes de auditoría.

Repositorios seleccionados:

| Repositorio | Ecosistemas y herramientas relevantes |
|---|---|
| [Ripgrep](https://github.com/BurntSushi/ripgrep) | Rust, Cargo, rustc |
| [PNPM](https://github.com/pnpm/pnpm) | TypeScript, Node.js, Rust según el job |
| [Tinygrad](https://github.com/tinygrad/tinygrad) | Python, tests |
| [PyTorch](https://github.com/pytorch/pytorch) | Python, C++, CUDA |
| [Vite](https://github.com/vitejs/vite) | TypeScript, Node.js, Vitest |

- [x] Obtener al menos 300 logs válidos de jobs fallidos (objetivo inicial: 500 candidatos).
- [x] Conservar los logs originales y generar un manifiesto con repositorio, workflow, job ID, run ID, intento, head SHA, tamaño y hash SHA-256.
- [x] Detectar archivos vacíos, incompletos, duplicados y fallos relacionados; conservar los reintentos como información auxiliar.
- [x] Analizar distribución por repositorio, herramientas, tamaño y número de líneas. Clasificar el ecosistema a nivel de job.
- [x] Reservar un conjunto de evaluación independiente antes de ajustar los filtros; agrupar casos relacionados para evitar contaminación entre particiones.

**Entregable:** `data/manifest.jsonl` y `data/reports/dataset-audit.json`.

### 1A.2. Indexación y normalización

- [ ] Asignar a cada línea un identificador original, empezando en 1, antes de modificar el contenido.
- [ ] Mantener dos representaciones: `raw` (texto literal) y `normalized` (texto procesable).
- [ ] Eliminar ANSI, timestamps del runner y ruido de formato únicamente en la copia normalizada.
- [ ] Definir y probar la convención de líneas LF/CRLF, líneas vacías y salto final.
- [ ] Implementar la reconstrucción de `evidence` a partir del identificador y el log original.

**Entregable:** indexador, normalizador y tests de fidelidad literal.

### 1A.3. Prueba de viabilidad e integración de RTK

- [ ] Registrar y fijar la versión de RTK; comprobar las opciones de `rtk pipe --help` y la disponibilidad de filtros TOML personalizados para stdin.
- [ ] Ejecutar RTK sobre una muestra de logs históricos y comparar entradas y salidas.
- [ ] Comprobar si conserva identificadores, altera texto, agrupa líneas o genera resúmenes sintéticos.
- [ ] Implementar un adaptador RTK con salida de identificadores conservados y advertencias, más un adaptador identidad para comparación y recuperación.
- [ ] Si el mapeo de líneas no es fiable, limitar RTK a bloques secundarios o adaptar el motor; nunca aceptar texto sintético como evidencia literal.
- [ ] Aislar la configuración del proyecto y verificar el funcionamiento local sin red.

**Entregable:** adaptador RTK, prueba de viabilidad documentada y tests de integración.

### 1A.4. Segmentación del log

- [ ] Detectar steps, grupos y herramientas mediante marcadores de GitHub Actions y patrones de salida.
- [ ] Identificar segmentos potencialmente causales sin asumir que el último error es la causa raíz.
- [ ] Aplicar filtrado intenso a ruido conocido y filtrado conservador a steps fallidos o desconocidos.
- [ ] Garantizar que el pipeline funciona con el texto del log, sin depender de metadatos de steps no presentes en el contrato de producción.

**Entregable:** segmentador de logs y fixtures representativos.

### 1A.5. Protección de información diagnóstica

- [ ] Detectar errores, tracebacks, assertions, diagnósticos del compilador, fallos de red y códigos de salida.
- [ ] Conservar ventanas de contexto alrededor de señales relevantes (probar inicialmente 3 líneas anteriores y 8 posteriores) y bloques multilínea completos cuando proceda.
- [ ] Proteger evidencias contradictorias y warnings potencialmente causales.
- [ ] Fusionar las líneas protegidas con las retenidas por RTK, manteniendo el orden original y los identificadores.
- [ ] Evitar que la detección de patrones se convierta prematuramente en una clasificación de causa.

**Entregable:** detector de señales y módulo de protección de contexto.

### 1A.6. Filtros específicos y presupuesto de tokens

- [ ] Desarrollar perfiles reutilizables por herramienta: GitHub Actions, Cargo/rustc, Pytest, Node/pnpm, TypeScript, Vitest, CMake/Ninja/CUDA y genérico.
- [ ] Versionar las reglas RTK/TOML que sean compatibles con la integración elegida.
- [ ] Comparar tres presupuestos orientativos: conservador (8.000 tokens), equilibrado (4.000) y agresivo (2.000).
- [ ] Medir tokens con un tokenizador provisional y, más adelante, con el del modelo definitivo.
- [ ] Si la información crítica supera el presupuesto, devolver `budget_exceeded` o `partial`, sin pérdida silenciosa. La política posterior deberá impedir `retry` en estos casos.

**Entregable:** perfiles de filtrado y constructor de contexto con control de presupuesto.

### 1A.7. Persistencia y reproducibilidad

- [ ] Separar `data/raw/`, `data/processed/v1/`, `data/annotations/`, `data/splits/` y `data/reports/`.
- [ ] Guardar contexto procesado, IDs retenidos y protegidos, estado, versión, advertencias y métricas por muestra.
- [ ] Poder regenerar el dataset procesado desde los originales y la configuración versionada.
- [ ] Mantener un único pipeline reutilizable para procesamiento offline e inferencia del servicio.

**Entregable:** dataset procesado v1 y comando `make preprocess`.

### 1A.8. Benchmark de preprocesamiento

Comparar las siguientes configuraciones sobre los mismos logs de desarrollo:

| Configuración | Descripción |
|---|---|
| A | Log original |
| B | Normalización sin RTK |
| C | Normalización + RTK estándar |
| D | Pipeline híbrido: segmentación, RTK, protección y presupuesto |

Como control adicional, probar el pipeline D sin RTK para aislar su contribución frente a la lógica propia.

- [ ] Medir reducción de bytes, líneas y tokens; latencia p50/p95 y memoria máxima.
- [ ] Revisar manualmente 25–50 logs de desarrollo, señalando fragmentos diagnósticos imprescindibles sin asignar todavía etiquetas de causa.
- [ ] Medir retención de evidencias de referencia y registrar ejemplos de pérdidas relevantes.
- [ ] Evaluar el coste de compresión frente a conservación diagnóstica.

**Entregable:** `data/reports/compression-benchmark.csv` y `make eval-preprocess`.

### 1A.9. Tests y cierre del preprocesador v1

- [ ] Tests unitarios: indexación, ANSI, timestamps, Unicode y finales de línea.
- [ ] Tests de integración: filtros RTK, segmentación, mapeo y recuperación ante fallos.
- [ ] Tests de contrato: evidencias literales, IDs válidos y límite de 20 evidencias en el empaquetado final.
- [ ] Tests de estrés: logs multimegabyte, líneas gigantes, timeouts, errores tempranos, duplicados y exceso de presupuesto.
- [ ] Tratar el contenido de los logs como datos no confiables, nunca como comandos ni instrucciones.
- [ ] Documentar decisiones, limitaciones y resultados iniciales en `DECISIONS.md` y `data/DATASHEET.md`.

**Entregable:** `make test-preprocess` y versión v1 congelada.

## Criterios de aceptación de la fase 1A

| Métrica | Objetivo |
|---|---|
| Dataset | ≥ 300 logs de fallos, ≥ 5 repositorios, ≥ 2 ecosistemas incluyendo TypeScript |
| Trazabilidad literal e IDs válidos | 100 % |
| Retención de líneas protegidas | 100 % en resultados completos |
| Retención de evidencias de referencia | ≥ 99 % como objetivo experimental |
| Logs procesados correctamente | ≥ 99 % como objetivo experimental |
| Determinismo del contenido | 100 % con entrada y configuración idénticas |
| Latencia p95 del preprocesador | ≤ 500 ms como presupuesto interno inicial |
| Memoria máxima del preprocesador | ≤ 256 MiB como presupuesto interno inicial |
| Compresión | Medir reducción y seleccionar el perfil según conservación diagnóstica |

Los objetivos de rendimiento y conservación propuestos deben validarse experimentalmente. No son resultados obtenidos ni requisitos adicionales de la empresa. El contrato exige para el sistema de inferencia completo un máximo de 6 GB de memoria y una latencia p95 ≤ 10 s.

## Fase 1B — Anotación y preparación del dataset

Comenzar tras validar y congelar el preprocesador v1.

- [ ] Definir criterios de etiquetado para `flaky`, `lint`, `type`, `test`, `build`, `infra` y `unknown`.
- [ ] Anotar y verificar manualmente al menos 100 casos, consultando los logs originales y, cuando proceda, el historial de reintentos.
- [ ] Conservar referencias a evidencias originales y registrar incertidumbres y casos ambiguos.
- [ ] Si se utiliza un modelo frontera como profesor, verificar sus etiquetas y documentar el procedimiento.
- [ ] Separar entrenamiento, validación y evaluación por grupos de casos relacionados; no utilizar resultados futuros como entradas del modelo.
- [ ] Completar `data/DATASHEET.md` con origen, criterios, distribución de clases y limitaciones.

**Entregable:** dataset anotado y particiones reproducibles para la fase 2 (ajuste y calibración del modelo).

## Prioridades inmediatas

1. Auditar el resultado del script de recolección.
2. Implementar la indexación y la reconstrucción literal.
3. Verificar la viabilidad de RTK sobre logs históricos.
4. Desarrollar segmentación, protección y filtros por herramientas.
5. Ejecutar el benchmark, documentar los resultados y congelar v1.
6. Iniciar la anotación de clases.

**Nota de alcance:** este plan parte del enunciado de la empresa, la propuesta técnica y el estado de desarrollo comunicado. No se han inspeccionado el script de descarga, los logs recolectados ni la instalación de RTK. Los presupuestos, perfiles y decisiones de implementación son propuestas sujetas a validación. Mantener commits incrementales sin squash y registrar las sesiones de IA, conforme al enunciado.
