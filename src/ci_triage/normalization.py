"""Shared, matching-only cleanup; original text and line numbers stay untouched."""

import re

ANSI_PATTERN = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
TIMESTAMP_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z(?: |$)")


def normalize_line(text: str) -> str:
    text = ANSI_PATTERN.sub("", text).removeprefix("\ufeff").removesuffix("\r")
    return TIMESTAMP_PATTERN.sub("", text, count=1)
