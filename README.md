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

Install (DATA ACQUIRE):

Install python dependencies:

``` pip install -r data/requirements.txt```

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