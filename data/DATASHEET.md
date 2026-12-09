Logs públicos de GitHub Actions.

Requisitos mínimos:

- 300 logs de fallos o más.
- 5 repositorios open source o más.
- 2 ecosistemas o más. Uno de ellos es TypeScript.
- 100 logs o más con la etiqueta verificada por ti, a mano.

Documenta el dataset en data/DATASHEET.md: origen, criterio de etiquetado, distribución de clases y limitaciones conocidas.

Repositorios:

Los repositorios suelen tener mas de un lenguaje

    - [Rust] Ripgrep - https://github.com/BurntSushi/ripgrep
    - [Rust] PNPM - https://github.com/pnpm/pnpm
    - [Python] Tinygrad - https://github.com/tinygrad/tinygrad
    - [Python] Pytorch - https://github.com/pytorch/pytorch
    - [Typescript] Vite - https://github.com/vitejs/vite
    - [Typescript] Papra - https://github.com/papra-hq/papra
    - [Typescript] Runtipi - https://github.com/runtipi/runtipi


# Adquisicion de datos

## Setup
```
<!-- .bashrc / .zshrc: -->
export DATASETS_DIR="~/Datasets"
export GITHUB_TOKEN="$(gh auth token)"
```

## Descarga de datos en crudo
``` 
python data/001-download_failed_raw_logs.py BurntSushi/ripgrep 200 --days 360 --windows 12
python data/001-download_failed_raw_logs.py pnpm/pnpm 200 --days 360 --windows 12
python data/001-download_failed_raw_logs.py tinygrad/tinygrad 200 --days 360 --windows 12
python data/001-download_failed_raw_logs.py pytorch/pytorch 200 --days 360 --windows 12
python data/001-download_failed_raw_logs.py vitejs/vite 200 --days 360 --windows 12
python data/001-download_failed_raw_logs.py papra-hq/papra 200 --days 360 --windows 12
```
Sobrerepresentar datos de lint y flaky para mejorar el aprendizaje:
Excalidraw e Invoice Ninja (lint): aplicaciones TypeScript con comprobaciones explícitas de lint en CI, seleccionadas para reforzar la representación de esta clase minoritaria.
Documenso y Actual Budget (flaky): aplicaciones con pruebas E2E mediante Playwright, seleccionadas por su potencial para proporcionar fallos intermitentes asociados a sincronización, temporización y aislamiento de tests.
```
python 001-download_failed_raw_logs.py excalidraw/excalidraw 200 --lint --workflow lint.yml --max-per-run 1 --days 90 --windows 6
python 001-download_failed_raw_logs.py invoiceninja/web 200 --lint --workflow analyse.yml --max-per-run 1 --days 90 --windows 6

python 001-download_failed_raw_logs.py actualbudget/actual 50 --flaky --max-per-run 1 --days 90 --windows 6
python 001-download_failed_raw_logs.py actualbudget/actual 50 --flaky --max-per-run 1 --days 90 --windows 6
```
## Auditoria de dataset y generacion de metadatos para el profesor
```
python data/002-audit-raw-dataset.py
```

## Labels
```
export OPENROUTER_API_KEY="xxxxxxxxxxxxxxx"
```
```
python 003-openrouter-label-dataset.py --limit 0
```

## Curate

```
python 004-curate-dataset.py --analyze-only
```

1. Eliminar redundancia diagnóstica.
2. Preservar la diversidad de mecanismos de fallo.
3. Mejorar la representación de clases minoritarias.
4. Reducir la sobrerrepresentación de determinados repositorios.
5. Conservar al menos 300 muestras y cumplir los requisitos del enunciado.

Varias iteraciones de --analyze-only, verificando manualmente las muestras problematicas, antes de ejecutar la curacion para generar el dataset definitivo.

```
python 004-curate-dataset.py --materialize
```

## Splits
```
python data/003-split-dataset.py
```

