"""Runtime paths independent of the working directory and source checkout."""

import os
from pathlib import Path


def resolve_path(variable: str, default: Path) -> Path:
    return Path(os.getenv(variable) or default).expanduser().resolve()


# XDG_DATA_HOME is optional; explicit project variables always take precedence.
DATA_HOME = resolve_path("XDG_DATA_HOME", Path.home() / ".local" / "share")
ARTIFACTS_DIR = resolve_path("ARTIFACTS_DIR", DATA_HOME / "ci-triage")
DATASETS_DIR = resolve_path("DATASETS_DIR", ARTIFACTS_DIR / "datasets")
MODELS_DIR = resolve_path("MODELS_DIR", ARTIFACTS_DIR / "models")

# Ship defaults inside the package, including in wheel installations.
CONFIGS_DIR = resolve_path("CONFIGS_DIR", Path(__file__).resolve().parent / "configs")
ASSETS_CONFIG = resolve_path("ASSETS_CONFIG", CONFIGS_DIR / "assets.toml")
