#!/usr/bin/env python3
"""Verify pinned dataset and GGUF models locally, without downloads or writes."""

from __future__ import annotations

import argparse
import logging

from asset_utils import ASSET_ERRORS, load_dataset_config, load_models_config, model_path, require_directory, verify_checksum
from ci_triage.paths import MODELS_DIR
from download_dataset import verify_dataset

LOGGER = logging.getLogger(__name__)


def verify_models() -> int:
    configs = load_models_config()
    require_directory(MODELS_DIR)
    failures = 0
    for name, config in configs.items():
        path = model_path(config)
        try:
            require_directory(path.parent)
            verify_checksum(path, config["sha256"])
        except ASSET_ERRORS as exc:
            LOGGER.error("Model %s: %s", name, exc)
            failures += 1
        else:
            LOGGER.info("Model %s: OK (%s)", name, path)
    return failures


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only", choices=("dataset", "models"), help="Verify only the selected asset type")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    failures = 0
    if args.only != "models":
        try:
            destination = verify_dataset(load_dataset_config())
        except ASSET_ERRORS as exc:
            LOGGER.error("Dataset: %s", exc)
            failures += 1
        else:
            LOGGER.info("Dataset archive and extracted files: OK (%s)", destination)
    if args.only != "dataset":
        try:
            failures += verify_models()
        except ASSET_ERRORS as exc:
            LOGGER.error("Models: %s", exc)
            failures += 1
    if failures:
        LOGGER.error("Asset verification failed (%d failure(s))", failures)
        return 1
    LOGGER.info("All selected assets verified successfully")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
