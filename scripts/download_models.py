#!/usr/bin/env python3
"""Install the pinned GGUF models. Run from the project with uv."""

from __future__ import annotations

import logging

from asset_utils import ASSET_ERRORS, ensure_file, load_models_config, model_path, require_directory
from ci_triage.paths import MODELS_DIR

LOGGER = logging.getLogger(__name__)


def install(configs: dict[str, dict[str, str]]) -> None:
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    require_directory(MODELS_DIR)
    for name, config in configs.items():
        destination = model_path(config)
        destination.parent.mkdir(exist_ok=True)
        require_directory(destination.parent)
        ensure_file(config, destination)
        LOGGER.info("Model %s (%s) ready at %s", name, config["revision"], destination)


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    try:
        install(load_models_config())
    except ASSET_ERRORS as exc:
        LOGGER.error("%s", exc)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
