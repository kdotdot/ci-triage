"""Shared configuration, download and integrity helpers for pinned assets."""

from __future__ import annotations

import hashlib
import logging
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import tomllib
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urlsplit
from urllib.request import HTTPRedirectHandler, build_opener

from ci_triage.paths import ASSETS_CONFIG, MODELS_DIR

LOGGER = logging.getLogger(__name__)
ASSET_ERRORS = (
    OSError,
    ValueError,
    KeyError,
    TypeError,
    RuntimeError,
    tarfile.TarError,
    URLError,
    subprocess.CalledProcessError,
    EOFError,
)


def load_config() -> dict:
    with ASSETS_CONFIG.open("rb") as stream:
        return tomllib.load(stream)


def validate_filename(value: str, label: str) -> None:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", value):
        raise ValueError(f"Invalid {label}: {value!r}")


def validate_url(value: str) -> None:
    url = urlsplit(value)
    if url.scheme != "https" or not url.hostname or url.username is not None or url.password is not None:
        raise ValueError("Asset URL must be HTTPS without embedded credentials")


def validate_config(section: object, label: str, fields: tuple[str, ...], suffix: str) -> dict[str, str]:
    if not isinstance(section, dict):
        raise ValueError(f"Expected a TOML table: [{label}]")
    for key in fields:
        if not isinstance(section.get(key), str) or not section[key].strip():
            raise ValueError(f"Missing or invalid [{label}].{key}")

    validate_filename(section["filename"], f"[{label}].filename")
    if not section["filename"].endswith(suffix):
        raise ValueError(f"Expected a {suffix} file in [{label}]")
    if not re.fullmatch(r"[a-fA-F0-9]{64}", section["sha256"]):
        raise ValueError(f"Expected a 64-character hexadecimal SHA-256 in [{label}]")
    validate_url(section["url"])
    return {key: section[key].lower() if key == "sha256" else section[key] for key in fields}


def load_dataset_config() -> dict[str, str]:
    config = validate_config(
        load_config()["dataset"], "dataset", ("name", "version", "filename", "url", "sha256"), ".tar.gz"
    )
    validate_filename(config["name"], "[dataset].name")
    if config["filename"] == config["name"]:
        raise ValueError("Archive filename and dataset directory must differ")
    return config


def load_models_config() -> dict[str, dict[str, str]]:
    models = load_config()["models"]
    if not isinstance(models, dict) or not models:
        raise ValueError("Expected at least one [models.<name>] table")
    result = {}
    locations: set[tuple[str, str]] = set()
    for name, section in models.items():
        config = validate_config(
            section, f"models.{name}", ("repository", "revision", "filename", "url", "sha256"), ".gguf"
        )
        validate_filename(config["revision"], f"[models.{name}].revision")
        location = (config["revision"].casefold(), config["filename"].casefold())
        if location in locations:
            raise ValueError(f"Duplicate model path: {model_path(config)}")
        locations.add(location)
        result[name] = config
    return result


def model_path(config: dict[str, str]) -> Path:
    """Resolve a pinned model under MODELS_DIR/<revision>/<filename>."""
    validate_filename(config["revision"], "Model revision")
    validate_filename(config["filename"], "Model filename")
    return MODELS_DIR / config["revision"] / config["filename"]


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify_checksum(path: Path, expected: str) -> None:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Missing or non-regular asset (symbolic links not allowed): {path}")
    actual = sha256(path)
    if actual != expected.lower():
        raise ValueError(f"SHA-256 mismatch for {path}\nExpected: {expected}\nActual:   {actual}")


def require_directory(path: Path) -> None:
    if path.is_symlink() or not path.is_dir():
        raise ValueError(f"Missing or invalid directory (symbolic links not allowed): {path}")


class HTTPSRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        validate_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download(url: str, destination: Path) -> None:
    """Use HTTPS, falling back to authenticated gh for private GitHub releases."""
    validate_url(url)
    opener = build_opener(HTTPSRedirectHandler())
    try:
        with opener.open(url, timeout=60) as response, destination.open("wb") as out:
            validate_url(response.geturl())
            shutil.copyfileobj(response, out)
    except HTTPError as exc:
        parts = urlsplit(url)
        match = re.fullmatch(r"/([^/]+)/([^/]+)/releases/download/([^/]+)/([^/]+)", parts.path)
        if exc.code not in (401, 403, 404) or parts.hostname != "github.com" or not match:
            raise
        if shutil.which("gh") is None:
            raise RuntimeError("GitHub download denied. For private releases, install gh and authenticate.") from exc
        owner, repo, tag, filename = (unquote(value) for value in match.groups())
        validate_filename(owner, "GitHub owner")
        validate_filename(repo, "GitHub repository")
        validate_filename(filename, "GitHub asset filename")
        LOGGER.info("Trying authenticated GitHub CLI download")
        subprocess.run(
            [
                "gh",
                "release",
                "download",
                "--repo",
                f"{owner}/{repo}",
                "--pattern",
                filename,
                "--output",
                str(destination),
                "--clobber",
                "--",
                tag,
            ],
            check=True,
        )


def ensure_file(config: dict[str, str], destination: Path) -> None:
    """Keep valid assets; publish only verified downloads, never overwrite existing files."""
    require_directory(destination.parent)
    if destination.exists() or destination.is_symlink():
        LOGGER.info("Verifying existing asset: %s", destination)
        verify_checksum(destination, config["sha256"])
        return

    LOGGER.info("Downloading %s", config["url"])
    with tempfile.TemporaryDirectory(prefix=".asset-download-", dir=destination.parent) as tmp:
        partial = Path(tmp) / destination.name
        download(config["url"], partial)
        verify_checksum(partial, config["sha256"])
        try:
            # Atomic publication without replacing a file created by another process.
            os.link(partial, destination)
        except FileExistsError:
            verify_checksum(destination, config["sha256"])
