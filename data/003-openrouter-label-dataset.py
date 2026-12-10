#!/usr/bin/env python3
"""Offline dataset input, remote teacher via OpenRouter. Python 3.10+; requests."""

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import requests

MODEL = "openai/gpt-6-luna"
URL = "https://openrouter.ai/api/v1/chat/completions"
CAUSES = ["flaky", "lint", "type", "test", "build", "infra", "unknown"]
ACTIONS = ["retry", "local-fix", "escalate", "needs-human"]
SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "cause": {"type": "string", "enum": CAUSES},
        "action": {"type": "string", "enum": ACTIONS},
        "rootCause": {"type": ["string", "null"]},
        "evidenceLines": {"type": "array", "items": {"type": "integer"}},
    },
    "required": ["cause", "action", "rootCause", "evidenceLines"],
}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read_jsonl(path, key):
    rows = {}
    with path.open(encoding="utf-8") as file:
        for line in file:
            if line.strip():
                row = json.loads(line)
                if row[key] in rows:
                    raise ValueError(f"Duplicate {key}: {row[key]}")
                rows[row[key]] = row
    return rows


def record_path(output, sid):
    slug = re.sub(r"[^A-Za-z0-9_.-]+", "_", sid)[:100]
    return output / f"{slug}-{sha(sid.encode())[:16]}.json"


def atomic_new(path, record):
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".annotation-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(record, file, ensure_ascii=False, indent=2, allow_nan=False)
            file.write("\n")
            file.flush()
            os.fsync(file.fileno())
        os.link(name, path)  # Fail rather than overwrite existing annotations.
    finally:
        Path(name).unlink(missing_ok=True)


def numbered_log(root, row):
    path = (root / row["rawPath"]).resolve()
    if not path.is_relative_to((root / "raw_gh_logs" / row["repo"]).resolve()):
        raise ValueError("rawPath outside repository")
    raw = path.read_bytes()
    if sha(raw) != row["sha256"]:
        raise ValueError("Log hash differs from manifest; rerun audit")
    parts = raw.split(b"\n")
    if parts[-1] == b"":
        parts.pop()
    if not parts or len(parts) != row["lines"]:
        raise ValueError("Invalid original line count")
    lines = [
        p.removesuffix(b"\r").decode("utf-8")
        if i < len(parts) - 1 or raw.endswith(b"\n")
        else p.decode("utf-8")
        for i, p in enumerate(parts)
    ]
    return "\n".join(f"{i} | {line}" for i, line in enumerate(lines, 1)), len(lines)


def validate(label, n):
    if not isinstance(label, dict) or set(label) != set(SCHEMA["required"]):
        raise ValueError("Invalid annotation fields")
    cause, action = label["cause"], label["action"]
    if cause not in CAUSES or action not in ACTIONS:
        raise ValueError("Invalid cause/action")
    if (action == "retry" and cause not in ("flaky", "infra")) or (
        action == "local-fix" and cause != "lint"
    ):
        raise ValueError("Invalid cause/action combination")
    desc, ids = label["rootCause"], label["evidenceLines"]
    if desc is not None and (not isinstance(desc, str) or not desc.strip() or len(desc) > 500):
        raise ValueError("Invalid rootCause")
    if (
        not isinstance(ids, list)
        or len(ids) > 20
        or any(type(i) is not int or not 1 <= i <= n for i in ids)
        or ids != sorted(set(ids))
    ):
        raise ValueError("Invalid evidenceLines")
    return label


def annotate(session, prompt, payload, n):
    response = session.post(
        URL,
        json={
            "model": MODEL,
            "messages": [
                {"role": "system", "content": prompt},
                {"role": "user", "content": payload},
            ],
            "max_tokens": 4096,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "FailureAnnotation", "strict": True, "schema": SCHEMA},
            },
            "provider": {"require_parameters": True},
        },
        timeout=(10, 300),
    )
    response.raise_for_status()
    data = response.json()
    choice = data["choices"][0]
    if choice.get("finish_reason") != "stop":
        raise ValueError(f"Incomplete response: {choice.get('finish_reason')}")
    label = validate(json.loads(choice["message"]["content"]), n)
    return label, data.get("model") or MODEL, data.get("usage", {})


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--prompt",
        type=Path,
        default=Path(__file__).parent / "prompts" / "AI_GEN_LABELING_PROMPT_v1.md",
        help="Canonical v1 reference annotation prompt",
    )
    p.add_argument("--include-suspect", action="store_true")
    p.add_argument("--audit-dir", type=Path, help="Default: $DATASETS_DIR/raw_gh_logs/audit")
    p.add_argument("--output-dir", type=Path)
    p.add_argument("--limit", type=int, default=5, help="Maximum API attempts; 0 = all pending")
    p.add_argument(
        "--max-input-bytes",
        type=int,
        default=1_000_000,
        help="Conservative request size guard, not a token count; 0 = disabled",
    )
    args = p.parse_args()
    if min(args.limit, args.max_input_bytes) < 0:
        p.error("Limits must be nonnegative")
    root = Path(os.environ["DATASETS_DIR"]).expanduser().resolve()
    audit_dir = (args.audit_dir or root / "raw_gh_logs/audit").expanduser().resolve()
    output = (args.output_dir or root / "raw_gh_logs/annotations").expanduser().resolve()
    # Never place annotations among originals or overwrite manifests.
    raw_root = (root / "raw_gh_logs").resolve()
    if output == raw_root or (
        output.is_relative_to(raw_root) and not output.is_relative_to(raw_root / "annotations")
    ):
        p.error("Output must be outside raw_gh_logs or within raw_gh_logs/annotations")
    rows = read_jsonl(audit_dir / "manifest.jsonl", "id")
    teacher = read_jsonl(audit_dir / "teacher-metadata.jsonl", "sampleId")
    if rows.keys() != teacher.keys():
        raise ValueError("Manifest and teacher metadata IDs disagree")
    keys = [(r["repo"].lower(), r["runId"]) for r in rows.values()]
    if len(set(keys)) != len(keys):
        raise ValueError("More than one job-log per run; rerun 002")
    prompt = args.prompt.expanduser().read_text(encoding="utf-8")
    if "Policy version: reference-actions-v4." not in prompt:
        raise ValueError("Use the canonical v4 prompt (no policy override)")
    version = f"{args.prompt.stem}@{sha(prompt.encode())[:12]}"
    existing = set()
    for f in output.glob("*.json"):
        sid = json.loads(f.read_text(encoding="utf-8"))["sampleId"]
        if sid in existing:
            raise ValueError(f"Duplicate existing annotation: {sid}")
        existing.add(sid)
    output.mkdir(parents=True, exist_ok=True)
    attempted = saved = failed = oversized = 0
    with requests.Session() as session:
        session.headers["Authorization"] = f"Bearer {os.environ['OPENROUTER_API_KEY']}"
        for sid, row in rows.items():
            if sid in existing or row["validationStatus"] not in (
                {"valid", "suspect"} if args.include_suspect else {"valid"}
            ):
                continue
            if args.limit and attempted >= args.limit:
                break
            try:
                log, n = numbered_log(root, row)
                meta = dict(teacher[sid]["metadata"])
                if {"previousAttempts", "localFixCapabilities", "logCoverage"} & meta.keys():
                    raise ValueError("Unexpected scenario fields in frozen teacher metadata")
                for key in ("repo", "headSha", "jobName", "runAttempt", "conclusion"):
                    if key not in meta or meta[key] != row[key]:
                        raise ValueError(f"Metadata mismatch: {key}")
                meta["logCoverage"] = {
                    "originalLineCount": n,
                    "mode": "full",
                    "visibleLineCount": n,
                }
                payload = (
                    json.dumps(
                        {"log": log, "metadata": meta},
                        ensure_ascii=False,
                        separators=(",", ":"),
                        allow_nan=False,
                    )
                    .replace("<|", r"\u003c|")
                    .replace("<think>", r"\u003cthink>")
                    .replace("</think>", r"\u003c/think>")
                )
                if (
                    args.max_input_bytes
                    and len(prompt.encode()) + len(payload.encode()) > args.max_input_bytes
                ):
                    oversized += 1
                    print(f"SKIP oversized: {sid}", flush=True)
                    continue
                attempted += 1
                label, model, usage = annotate(session, prompt, payload, n)
                atomic_new(
                    record_path(output, sid),
                    {
                        "schemaVersion": "1.0",
                        "sampleId": sid,
                        "annotation": label,
                        "createdAt": datetime.now(timezone.utc)
                        .isoformat(timespec="seconds")
                        .replace("+00:00", "Z"),
                        "modelName": model,
                        "promptVersion": version,
                        "reviewStatus": "unreviewed",
                    },
                )
                saved += 1
                print(f"{sid}: {label['cause']} / {label['action']} | usage={usage}", flush=True)
            except (
                requests.RequestException,
                OSError,
                ValueError,
                KeyError,
                TypeError,
                IndexError,
            ) as exc:
                failed += 1
                print(f"FAILED {sid}: {exc}", file=sys.stderr, flush=True)
                if (
                    isinstance(exc, requests.HTTPError)
                    and exc.response is not None
                    and exc.response.status_code in (401, 402, 403, 429)
                ):
                    break  # Authentication, credits, permissions or rate limit.
    print(f"API attempts={attempted} | saved={saved} | failed={failed} | oversized={oversized}")
    return int(failed > 0)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, TypeError) as exc:
        sys.exit(f"Error: {exc}")
