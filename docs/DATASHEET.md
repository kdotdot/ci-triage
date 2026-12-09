# DATASHEET — failed_gh_ci

## Origen y composición

Dataset de logs públicos de GitHub Actions para entrenar y evaluar sistemas de diagnóstico de fallos de CI y selección de acciones de triage. Cada muestra corresponde a un job fallido de un run distinto dentro de su repositorio. Los logs se conservan sin compresión diagnóstica, con sus metadatos y anotaciones.

| Indicador | Dataset final |
|---|---:|
| Logs | 386 |
| Repositorios open source | 10 |
| Ecosistemas | TypeScript/JavaScript, Python, Rust (entre otros) |
| Etiquetas revisadas manualmente | 128 (33,2 %) |
| Familias diagnósticas estimadas | 324 |
| Tamaño de los logs | 94,1 MB |
| Líneas de log (mediana / máximo) | 628,5 / 28.931 |
| Periodo de creación de las ejecuciones (UTC) | 08/09/2026–07/12/2026 |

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
