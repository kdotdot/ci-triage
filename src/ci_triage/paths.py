import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]

# Variables de entorno o default path para los datos, modelos y artefactos
def resolve_path(variable: str, default: Path) -> Path:
    return Path(
        os.getenv(variable) or default
    ).expanduser().resolve()


ARTIFACTS_DIR = resolve_path(
    "ARTIFACTS_DIR",
    PROJECT_ROOT / "artifacts",
)

DATASETS_DIR = resolve_path(
    "DATASETS_DIR",
    ARTIFACTS_DIR / "datasets",
)

MODELS_DIR = resolve_path(
    "MODELS_DIR",
    ARTIFACTS_DIR / "models",
)

CONFIGS_DIR = PROJECT_ROOT / "configs"
ASSETS_CONFIG = CONFIGS_DIR / "assets.toml"