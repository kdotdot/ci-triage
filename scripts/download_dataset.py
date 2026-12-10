#!/usr/bin/env python3
"""Install the pinned curated CI dataset. Run from the project with uv."""

from __future__ import annotations

import hashlib
import logging
import re
import shutil
import subprocess
import tarfile
import tempfile
import tomllib
from pathlib import Path, PurePosixPath
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urlsplit
from urllib.request import urlopen

from ci_triage.paths import ASSETS_CONFIG, DATASETS_DIR

LOGGER = logging.getLogger(__name__)


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify_checksum(path: Path, expected: str) -> None:
    actual = sha256(path)
    if actual != expected:
        raise ValueError(f"SHA-256 mismatch for {path}\nExpected: {expected}\nActual:   {actual}")


def load_config() -> dict[str, str]:
    with ASSETS_CONFIG.open("rb") as stream:
        dataset = tomllib.load(stream)["dataset"]

    fields = ("name", "version", "filename", "url", "sha256")
    for key in fields:
        if not isinstance(dataset.get(key), str) or not dataset[key].strip():
            raise ValueError(f"Missing or invalid [dataset].{key}")

    for key in ("name", "filename"):
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", dataset[key]):
            raise ValueError(f"Invalid [dataset].{key}: {dataset[key]!r}")

    if not dataset["filename"].endswith(".tar.gz"):
        raise ValueError("Expected a .tar.gz dataset archive")
    if dataset["filename"] == dataset["name"]:
        raise ValueError("Archive filename and dataset directory must differ")
    if not re.fullmatch(r"[a-fA-F0-9]{64}", dataset["sha256"]):
        raise ValueError("Expected a 64-character hexadecimal SHA-256")
    url = urlsplit(dataset["url"])
    if url.scheme != "https" or not url.hostname or url.username or url.password:
        raise ValueError("Dataset URL must be HTTPS without embedded credentials")

    return {key: dataset[key].lower() if key == "sha256" else dataset[key] for key in fields}


def download(url: str, destination: Path) -> None:
    """Use HTTPS, falling back to authenticated gh for private GitHub releases."""
    try:
        with urlopen(url, timeout=60) as response, destination.open("wb") as out:
            if urlsplit(response.geturl()).scheme != "https":
                raise ValueError("Dataset download redirected to a non-HTTPS URL")
            shutil.copyfileobj(response, out)
    except HTTPError as exc:
        parts = urlsplit(url)
        match = re.fullmatch(r"/([^/]+)/([^/]+)/releases/download/([^/]+)/([^/]+)", parts.path)
        if exc.code not in (401, 403, 404) or parts.hostname != "github.com" or not match:
            raise
        if shutil.which("gh") is None:
            raise RuntimeError(
                "GitHub download denied. For private releases, install gh and authenticate."
            ) from exc
        owner, repo, tag, filename = (unquote(value) for value in match.groups())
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


def ensure_archive(config: dict[str, str], archive: Path) -> None:
    if archive.is_symlink():
        raise ValueError(f"Refusing symbolic-link archive: {archive}")
    if archive.exists():
        if not archive.is_file():
            raise ValueError(f"Archive is not a regular file: {archive}")
        LOGGER.info("Verifying existing archive: %s", archive)
        verify_checksum(archive, config["sha256"])
        return

    LOGGER.info("Downloading %s", config["url"])
    # The final filename only appears after the complete download passes SHA-256.
    with tempfile.TemporaryDirectory(prefix=".dataset-download-", dir=archive.parent) as tmp:
        partial = Path(tmp) / archive.name
        download(config["url"], partial)
        verify_checksum(partial, config["sha256"])
        partial.rename(archive)


def archive_files(archive: tarfile.TarFile, name: str) -> dict[PurePosixPath, tarfile.TarInfo]:
    """Accept a single named root or a flat archive of regular files/directories."""
    members: dict[PurePosixPath, tarfile.TarInfo] = {}
    for member in archive.getmembers():
        path = PurePosixPath(member.name)
        if (
            path.is_absolute()
            or ".." in path.parts
            or "\\" in member.name
            or not (member.isfile() or member.isdir())
        ):
            raise ValueError(f"Unsafe or unsupported archive entry: {member.name!r}")
        if not path.parts:
            if member.isdir():
                continue
            raise ValueError(f"Invalid archive entry: {member.name!r}")
        if path in members:
            raise ValueError(f"Duplicate archive entry: {member.name!r}")
        members[path] = member

    wrapped = bool(members) and all(path.parts[0] == name for path in members)
    files: dict[PurePosixPath, tarfile.TarInfo] = {}
    for path, member in members.items():
        if not member.isfile():
            continue
        relative = PurePosixPath(*path.parts[1:]) if wrapped else path
        if not relative.parts:
            raise ValueError("Dataset root cannot be a regular file")
        files[relative] = member

    for path in files:
        if any(parent in files for parent in path.parents):
            raise ValueError(f"Archive contains conflicting file paths: {path}")

    required = {
        "manifest.jsonl",
        "teacher-metadata.jsonl",
        "families.jsonl",
        "pair-scores.jsonl",
        "curation-audit.json",
        "splits/split-audit.json",
    }
    missing = required - {path.as_posix() for path in files}
    if missing:
        raise ValueError(f"Missing dataset files: {', '.join(sorted(missing))}")
    for directory in ("logs", "annotations", "splits"):
        if not any(path.parts[0] == directory and len(path.parts) > 1 for path in files):
            raise ValueError(f"Missing or empty dataset directory: {directory}/")
    return files


def copy_files(
    archive: tarfile.TarFile,
    files: dict[PurePosixPath, tarfile.TarInfo],
    destination: Path,
) -> None:
    # No extractall(): paths have been validated; links and special files are rejected.
    for relative, member in files.items():
        target = destination.joinpath(*relative.parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        stream = archive.extractfile(member)
        if stream is None:
            raise ValueError(f"Cannot read archive member: {member.name}")
        with stream, target.open("xb") as out:
            shutil.copyfileobj(stream, out)


def verify_installation(
    archive: tarfile.TarFile,
    files: dict[PurePosixPath, tarfile.TarInfo],
    destination: Path,
) -> None:
    """Compare installed regular files with the verified archive without overwriting."""
    actual: set[PurePosixPath] = set()
    for path in destination.rglob("*"):
        if path.is_symlink():
            raise ValueError(f"Unexpected symbolic link in installed dataset: {path}")
        if path.is_dir():
            continue
        if not path.is_file():
            raise ValueError(f"Unexpected non-regular file in installed dataset: {path}")
        actual.add(PurePosixPath(path.relative_to(destination).as_posix()))

    if actual != files.keys():
        missing = sorted(str(path) for path in files.keys() - actual)
        extra = sorted(str(path) for path in actual - files.keys())
        raise ValueError(
            f"Installed dataset file set differs (missing: {missing[:5]}, extra: {extra[:5]})"
        )

    for relative, member in files.items():
        path = destination.joinpath(*relative.parts)
        stream = archive.extractfile(member)
        if stream is None:
            raise ValueError(f"Cannot read archive member: {member.name}")
        with stream:
            expected = hashlib.file_digest(stream, "sha256").hexdigest()
        if path.stat().st_size != member.size or sha256(path) != expected:
            raise ValueError(f"Installed dataset file differs: {path}")


def install(config: dict[str, str]) -> Path:
    DATASETS_DIR.mkdir(parents=True, exist_ok=True)
    archive_path = DATASETS_DIR / config["filename"]
    destination = DATASETS_DIR / config["name"]

    ensure_archive(config, archive_path)
    with tarfile.open(archive_path, "r:gz") as archive:
        files = archive_files(archive, config["name"])
        if destination.is_symlink():
            raise ValueError(f"Refusing symbolic-link dataset: {destination}")
        if destination.exists():
            if not destination.is_dir():
                raise ValueError(f"Dataset destination is not a directory: {destination}")
            LOGGER.info("Verifying existing dataset: %s", destination)
            try:
                verify_installation(archive, files, destination)
            except ValueError as exc:
                raise ValueError(
                    f"{exc}\nExisting dataset left unchanged. Move it aside and rerun if you want to install the pinned version."
                ) from exc
        else:
            LOGGER.info("Extracting dataset: %s", destination)
            with tempfile.TemporaryDirectory(prefix=".dataset-extract-", dir=DATASETS_DIR) as tmp:
                staging = Path(tmp) / config["name"]
                staging.mkdir()
                copy_files(archive, files, staging)
                if destination.exists() or destination.is_symlink():
                    raise ValueError(f"Dataset appeared during installation: {destination}")
                staging.rename(destination)
    return destination


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    try:
        config = load_config()
        destination = install(config)
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        RuntimeError,
        tarfile.TarError,
        URLError,
        subprocess.CalledProcessError,
        EOFError,
    ) as exc:
        LOGGER.error("%s", exc)
        return 1
    LOGGER.info("Dataset %s v%s ready at %s", config["name"], config["version"], destination)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
