# Organización del repositorio

`src/ci-triage`:  Núcleo del servicio. Código necesario en producción
`data`:  Adquisición, curación y documentación del dataset
`client`:  Cliente TypeScript minimo
`evaluation`:  Metodología experimental
`training`:  Ajuste del modelo local
`configs`:  Configuraciones experimentales
`scripts`:  Instalación y distribución
`tests`:  Tests Python
`artifacts`:  Archivos descargados o generados; gitignored

## Dependencias Python y entrenamiento

El proyecto utiliza **uv**. Las dependencias se declaran en `pyproject.toml` y
se resuelven en `uv.lock`. Ejecuta estos comandos desde la raíz del repositorio.

Para crear el grupo `training` dentro de `[dependency-groups]` e instalarlo junto
al extra de inferencia:

```bash
uv add --group training --no-sync torch peft accelerate safetensors
uv sync --group training --extra inference
```

El primer comando actualiza `pyproject.toml` y `uv.lock`; solo es necesario para
dar de alta el grupo. `transformers` ya pertenece a las dependencias principales
y `llama-cpp-python` al extra `inference`.

Para entrenar durante tres épocas y exportar los modelos base y ajustado a GGUF
con la misma cuantización:

```bash
uv run --group training --extra inference python training/train-lora.py \
  --dataset-dir /ruta/failed_gh_ci \
  --llama-cpp-dir /ruta/llama.cpp \
  --output-dir artifacts/lora-poc-v1 \
  --n-ctx 4096 --max-tokens 192 --compression-tokens 4096 \
  --quantization Q4_K_M --n-threads 8
```

Sustituye las rutas por las locales. Necesitas los modelos HF/GGUF, una GPU CUDA
con BF16 y las herramientas de conversión de llama.cpp. Consulta
[training/README.md](training/README.md) para preparar el entorno, auditar los
datos sin entrenar, exportar un adaptador existente y evaluar ambos modelos.

## Adquisición de datos

Install (DATA ACQUIRE):

Install python dependencies:

```bash
uv sync
```

Install gh:
macos: brew install gh
ubuntu: sudo apt-get install gh
fedora: sudo dnf install gh

``` gh auth login --hostname github.com --web ```

Update .zshrc / .bashrc:
``` export GITHUB_TOKEN="$(gh auth token)"  ```

Install uv:
sudo dnf install uv

Install node26 y npm:
sudo dnf install -y nodejs26 nodejs26-bin nodejs26-npm nodejs26-npm-bin

Install rust & rtk:

curl -fsSL https://raw.githubusercontent.com/rtk-ai/rtk/refs/heads/master/install.sh | sh

export DATASETS_DIR="~/Datasets"
export MODELS_DIR="~/models"
export GITHUB_TOKEN="$(gh auth token)"

## Entrenamiento
Compilar llama.cpp para cuantizar modelos
```
git clone https://github.com/ggml-org/llama.cpp.git "$HOME/llama.cpp"

cd "$HOME/llama.cpp"

cmake -B build -DCMAKE_BUILD_TYPE=Release -DGGML_CUDA=OFF

cmake --build build --target llama-quantize -j "$(nproc)"
```
