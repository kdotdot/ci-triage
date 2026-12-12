"""Prepare the three frontier references offline. Only --send enables paid requests."""

import argparse
import fcntl
import json
import os
import sys
from contextlib import ExitStack
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Annotated

import requests
from pydantic import BaseModel, ConfigDict, Field, StrictInt
from tqdm import tqdm

from ci_triage import compression
from ci_triage.configuration import load_pipeline_config
from ci_triage.configuration.factory import close_components, describe_pipeline
from ci_triage.configuration.registry import resolve_component
from ci_triage.contracts import Action, Cause, TriageResult
from ci_triage.models import Split

from .config import Suite
from .metrics import make_compression_metrics
from .reference import VARIANTS, FrontierUsage, SavedPrediction
from .runner import add_dataset_args, dataset_inputs
from .storage import Snapshot, append_prediction, canonical, digest, file_hash, read_predictions, write_json

PROMPT = Path(__file__).parent / "prompts/frontier_triage_v1.md"
URL = "https://openrouter.ai/api/v1/chat/completions"


class Answer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cause: Cause
    action: Action
    confidence: float = Field(strict=True, ge=0, le=1, allow_inf_nan=False)
    evidenceLines: list[Annotated[StrictInt, Field(ge=1)]] = Field(max_length=20)
    summary: str = Field(max_length=500)


def parameters(config):
    return {
        "model": config.model,
        "max_tokens": config.max_tokens,
        "temperature": 0,
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": "TriageAnswer", "strict": True, "schema": Answer.model_json_schema()},
        },
        "provider": {"require_parameters": True},
    }


def prepare_input(request, compressor, tokenizer, budget, raw_tokens, prompt, params):
    start = perf_counter()
    compressed = compressor.compress_log(request.log, tokenizer, budget)
    rendered = compressed.render()
    elapsed = (perf_counter() - start) * 1000
    payload = request.model_dump(mode="json", by_alias=True)
    payload["log"] = rendered
    content = canonical(payload).replace("<", r"\u003c")
    body = {
        **params,
        "messages": [{"role": "system", "content": prompt}, {"role": "user", "content": content}],
    }
    details = {
        "payload_sha256": digest(canonical(body).encode()),
        "selected_lines": [line.line_number for line in compressed.text],
        "compression_ms": elapsed,
        "compression": make_compression_metrics(
            request.log, rendered, raw_tokens, tokenizer.count_tokens(rendered), budget
        ),
    }
    return body, details


def parse_result(content, raw, selected, model, elapsed):
    answer = Answer.model_validate_json(content)
    ids = answer.evidenceLines
    if ids != sorted(set(ids)) or not set(ids).issubset(selected):
        raise ValueError("Invalid evidence lines")
    lines = raw.splitlines()
    return TriageResult(
        cause=answer.cause,
        action=answer.action,
        confidence=answer.confidence,
        summary=answer.summary,
        evidence=[{"line": i, "text": lines[i - 1]} for i in ids],
        model={"name": model, "version": "unspecified"},
        latency_ms=elapsed,
    )


def predict(session, body, raw, details):
    start = perf_counter()
    try:
        response = session.post(URL, json=body, timeout=(10, 300), allow_redirects=False)
    except requests.RequestException as exc:
        # A timeout may already have incurred a charge. Never retry automatically.
        return {"error_type": type(exc).__name__, "remote_ms": (perf_counter() - start) * 1000}
    info = {"remote_ms": (perf_counter() - start) * 1000}
    code = response.status_code
    try:
        data = response.json()
    except ValueError:
        data = {}
    if not isinstance(data, dict):
        data = {}
    if code == 200 and isinstance(data.get("error"), dict):
        code = data["error"].get("code") or 500
    if str(code) in {"401", "402", "403", "429"}:
        raise RuntimeError(f"OpenRouter HTTP {code}. Stopped before the next request.")
    if code != 200:
        context = code == 413 or "context" in str(data.get("error", "")).lower()
        return {**info, "error_type": "context_limit" if context else f"HTTP_{code}"}
    try:
        info["usage"] = FrontierUsage.model_validate(data.get("usage") or {})
        if isinstance(data.get("provider"), str):
            info["provider"] = data["provider"]
        model = data.get("model") or body["model"]
        if not isinstance(model, str):
            raise ValueError("Invalid response model")
        info["response_model"] = model
        choice = data["choices"][0]
        if choice["finish_reason"] != "stop":
            return {**info, "error_type": "incomplete_response"}
        info["result"] = parse_result(
            choice["message"]["content"], raw, details["selected_lines"], info["response_model"], info["remote_ms"]
        )
    except (ValueError, KeyError, TypeError, IndexError):
        info["error_type"] = "invalid_response"
    return info


def compression_sources():
    root = Path(compression.__file__).parent.parent
    sources = [root / name for name in ("normalization.py", "tokenizer.py", "models.py")]
    sources.extend((root / "compression").rglob("*.py"))
    return {str(path.relative_to(root)): file_hash(path) for path in sorted(sources)}


def checkpoint(directory, signature, stack):
    directory.mkdir(parents=True, exist_ok=True)
    lock = stack.enter_context((directory / ".lock").open("a"))
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    path = directory / "predictions.jsonl"
    meta = directory / "run.json"
    if meta.exists():
        manifest = json.loads(meta.read_text())
        if manifest["signature"] != signature:
            raise ValueError("Frontier inputs or settings changed. Use a new --frontier-dir")
        if manifest.get("completed") and file_hash(path) != manifest["predictions_sha256"]:
            raise ValueError("Changed frontier predictions")
    else:
        if path.exists():
            raise ValueError("Missing frontier run.json")
        manifest = {"signature": signature, "started_at": datetime.now(UTC).isoformat(), "completed": False}
        write_json(meta, manifest)
    saved = {}
    for value in read_predictions(path, repair_tail=True):
        row = SavedPrediction.model_validate(value)
        key = (row.sampleId, row.experiment)
        if (
            key in saved
            or row.experiment not in VARIANTS
            or row.request_sha256 != signature["requests"].get(row.sampleId)
        ):
            raise ValueError("Invalid frontier checkpoint")
        saved[key] = row
    return manifest, saved, stack.enter_context(path.open("a", encoding="utf-8"))


def generate(config, snapshot, split, directory, *, send=False, progress=False, max_log_tokens=None):
    prompt = PROMPT.read_text(encoding="utf-8")
    params = parameters(config)
    spec = describe_pipeline(load_pipeline_config("positive-rules"), check_resources=True)["config"]["tokenizer"]
    compressors = {name: resolve_component("compressor", key)() for name, key in VARIANTS.items()}
    totals = {
        name: {
            "samples": 0,
            "saved": 0,
            "errors": 0,
            "log_tokens": 0,
            "max_log_tokens": 0,
            "over_budget": 0,
            "skipped": 0,
        }
        for name in VARIANTS
    }
    with ExitStack() as stack:
        tokenizer = resolve_component("tokenizer", spec["type"])(**spec["kwargs"])
        stack.callback(close_components, tokenizer)
        saved = {}
        if send:
            signature = {
                "split": split.value,
                "variants": VARIANTS,
                "requests": {i["sampleId"]: i["request_sha256"] for i in snapshot.identities()},
                "prompt_version": PROMPT.stem,
                "prompt_sha256": digest(prompt.encode()),
                "parameters": params,
                "compression_sources": compression_sources(),
                "compression_max_tokens": config.compression_max_tokens,
                "max_log_tokens": max_log_tokens,
                "tokenizer_sha256": file_hash(spec["kwargs"]["model_name"]),
            }
            manifest, saved, file = checkpoint(directory, signature, stack)
            session = stack.enter_context(requests.Session())
            session.headers["Authorization"] = f"Bearer {os.environ['OPENROUTER_API_KEY']}"
        bar = stack.enter_context(tqdm(total=snapshot.count * len(VARIANTS), unit="request", disable=not progress))
        for request, _, identity in snapshot:
            sid = identity["sampleId"]
            raw_tokens = tokenizer.count_tokens(request.log)
            for name, compressor in compressors.items():
                body, details = prepare_input(
                    request, compressor, tokenizer, config.compression_max_tokens, raw_tokens, prompt, params
                )
                stats = totals[name]
                metrics = details["compression"]
                stats["samples"] += 1
                stats["log_tokens"] += metrics.processed_tokens
                stats["max_log_tokens"] = max(stats["max_log_tokens"], metrics.processed_tokens)
                stats["over_budget"] += int(not metrics.within_budget)
                skipped = max_log_tokens is not None and metrics.processed_tokens > max_log_tokens
                stats["skipped"] += int(skipped)
                if send:
                    row = saved.get((sid, name))
                    if row is not None:
                        if row.payload_sha256 != details["payload_sha256"]:
                            raise ValueError(f"Changed frontier input for {sid} / {name}")
                        stats["saved"] += 1
                    else:
                        response = (
                            {"error_type": "log_token_limit"}
                            if skipped
                            else predict(session, body, request.log, details)
                        )
                        row = SavedPrediction(
                            experiment=name,
                            sampleId=sid,
                            request_sha256=identity["request_sha256"],
                            **details,
                            **response,
                        )
                        append_prediction(file, row.model_dump(mode="json", by_alias=True))
                    stats["errors"] += int(row.error_type is not None)
                bar.update()
        if send and not manifest["completed"]:
            manifest.update(
                completed=True,
                finished_at=datetime.now(UTC).isoformat(),
                predictions_sha256=file_hash(directory / "predictions.jsonl"),
            )
            write_json(directory / "run.json", manifest)
    return totals


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    add_dataset_args(parser)
    parser.add_argument("--limit", type=int, help="First N selected samples in manifest order")
    parser.add_argument("--model", help="Override the model in the suite")
    parser.add_argument("--max-log-tokens", type=int, help="Skip larger logs using the local tokenizer estimate")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Only prepare and count inputs (default)")
    mode.add_argument("--send", action="store_true", help="Send logs to OpenRouter and save paid responses")
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be positive")
    if args.max_log_tokens is not None and args.max_log_tokens < 1:
        parser.error("--max-log-tokens must be positive")
    if args.send and not os.getenv("OPENROUTER_API_KEY"):
        parser.error("--send requires OPENROUTER_API_KEY")
    suite = Suite.read(args.config)
    config = suite.frontier
    if not config:
        parser.error("Missing [frontier] in evaluation config")
    if args.model is not None:
        config = type(config).model_validate({**config.model_dump(), "model": args.model})
    loader, ids = dataset_inputs(args, parser)
    directory = args.frontier_dir or config.directory / args.split
    progress = sys.stderr.isatty() if args.progress is None else args.progress
    with TemporaryDirectory(prefix="ci-triage-frontier-") as temp:
        snapshot = Snapshot(Path(temp) / "samples.sqlite")
        try:
            snapshot.prepare(loader, Split(args.split), ids, suite.seed, limit=args.limit)
            totals = generate(
                config,
                snapshot,
                Split(args.split),
                directory,
                send=args.send,
                progress=progress,
                max_log_tokens=args.max_log_tokens,
            )
        finally:
            snapshot.close()
    print(
        json.dumps({"dry_run": not args.send, "split": args.split, "model": config.model, "variants": totals}, indent=2)
    )
    if any(t["errors"] for t in totals.values()):
        raise SystemExit(2)


if __name__ == "__main__":
    main()
