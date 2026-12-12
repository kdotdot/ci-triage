"""Run production pipelines once, persist each prediction and resume compatible runs."""

import argparse
import fcntl
import importlib.metadata
import json
import os
import platform
import random
import subprocess
import sys
from contextlib import ExitStack
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from uuid import uuid4

import numpy as np
from tqdm import tqdm

from ci_triage.configuration.factory import close_components, describe_pipeline
from ci_triage.configuration.loader import is_config_path
from ci_triage.loader import Dataloader
from ci_triage.models import Split
from ci_triage.paths import DATASETS_DIR

from .config import Suite
from .end_to_end import evaluate, result_outcome
from .metrics import score
from .reference import VARIANTS, FrontierReference, SavedPrediction, read_frontier
from .report import print_table, regenerate
from .resources import MemoryMonitor
from .storage import Snapshot, append_prediction, canonical, digest, file_hash, read_predictions, write_json

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = PROJECT_ROOT / "evaluation/configs/production.toml"


def seed_everything(seed):
    random.seed(seed)
    np.random.seed(seed)
    if "torch" in sys.modules:
        sys.modules["torch"].manual_seed(seed)


def provenance(specs):
    sources = {}
    for directory in (PROJECT_ROOT / "src", PROJECT_ROOT / "evaluation"):
        for path in sorted(directory.rglob("*.py")):
            if "results" not in path.relative_to(PROJECT_ROOT).parts:
                sources[str(path.relative_to(PROJECT_ROOT))] = file_hash(path)
    artifacts, pipelines = {}, {}
    for spec in specs:
        description = describe_pipeline(spec.config, check_resources=True)
        pipelines[spec.name] = {
            "source": spec.source,
            "declared_config": spec.config.model_dump(mode="json"),
            **description,
        }
        if is_config_path(spec.source):
            pipelines[spec.name]["config_file_sha256"] = file_hash(spec.source)
        for resource in description["resources"].values():
            path = Path(resource["path"])
            for item in sorted(path.rglob("*")) if path.is_dir() else [path]:
                if item.is_file() and str(item) not in artifacts:
                    artifacts[str(item)] = file_hash(item)

    def git(*args):
        result = subprocess.run(["git", *args], cwd=PROJECT_ROOT, capture_output=True, text=True, check=False)
        return result.stdout.strip() if result.returncode == 0 else None

    return {
        "git_commit": git("rev-parse", "HEAD"),
        "git_status": git("status", "--porcelain"),
        "source_hashes": sources,
        "artifact_hashes": artifacts,
        "pipelines": pipelines,
        "python": sys.version,
        "platform": platform.platform(),
        "machine": platform.machine(),
        "packages": {d.metadata["Name"]: d.version for d in importlib.metadata.distributions() if d.metadata["Name"]},
        "environment": {key: os.getenv(key) for key in ("PYTHONHASHSEED", "OMP_NUM_THREADS", "MKL_NUM_THREADS")},
    }


def verify_prefix(rows, identities):
    if len(rows) > len(identities):
        raise ValueError("Saved predictions exceed dataset selection")
    for row, identity in zip(rows, identities[: len(rows)], strict=True):
        if any(row.get(key) != value for key, value in identity.items()) or row.get("status") not in {"ok", "error"}:
            raise ValueError("Saved predictions do not match dataset order/identity")


def evaluate_sample(request, record, pipeline, prediction, rate):
    details = prediction.details() if isinstance(prediction, SavedPrediction) else {}
    if isinstance(prediction, SavedPrediction) and prediction.error_type:
        return {**details, "status": "error", "error_type": prediction.error_type, "error": prediction.error_type}
    start = perf_counter()
    try:
        if prediction is None:
            outcome = evaluate(request, pipeline=pipeline)
        else:
            outcome = result_outcome(request, prediction.result)
        elapsed = (perf_counter() - start) * 1000
        details["evaluation_overhead_ms"] = max(0, elapsed - (outcome.details["latency_ms"] or 0))
        start_score = perf_counter()
        outcome.details.update(details)
        row = score(outcome, request, record, rate)
        row["scoring_ms"] = (perf_counter() - start_score) * 1000
        return row
    except Exception as exc:
        return {
            **details,
            "status": "error",
            "error_type": type(exc).__name__,
            "error": str(exc),
            "failed_call_ms": (perf_counter() - start) * 1000,
        }


def run_pipeline(spec, snapshot, directory, session_id, rate, progress, reference=None):
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "predictions.jsonl"
    identities = snapshot.identities()
    if reference is not None:
        identities = [row for row in identities if row["sampleId"] in reference]
    saved = read_predictions(path, repair_tail=True)
    verify_prefix(saved, identities)
    meta_path = directory / "experiment.json"
    metadata = (
        json.loads(meta_path.read_text())
        if meta_path.exists()
        else {
            "kind": "frontier" if reference is not None else "local",
            "sessions": [],
            "peak_rss_bytes": None,
            "memory_scope": "process RSS sampled every 20 ms, including initialization; may miss shorter peaks",
        }
    )
    if len(saved) == len(identities):
        return
    session = {"id": session_id, "reused_predictions": len(saved), "new_predictions": 0}
    metadata["sessions"].append(session)
    write_json(meta_path, metadata)
    with ExitStack() as stack:
        monitor = stack.enter_context(MemoryMonitor()) if reference is None else None
        try:
            start = perf_counter()
            seed_everything(snapshot.seed)
            pipeline = spec.build() if reference is None else None
            if pipeline is not None:
                stack.callback(close_components, pipeline)
            session["initialization_ms"] = (perf_counter() - start) * 1000 if pipeline is not None else None
            with (
                path.open("a", encoding="utf-8") as file,
                tqdm(
                    total=len(identities),
                    initial=len(saved),
                    desc=directory.name,
                    unit="log",
                    disable=not progress,
                    file=sys.stderr,
                ) as bar,
            ):
                position = 0
                for request, record, identity in snapshot:
                    if reference is not None and record.sampleId not in reference:
                        continue
                    position += 1
                    if position <= len(saved):
                        continue
                    seed_everything(identity["seed"])
                    prediction = reference[record.sampleId] if reference is not None else None
                    result = evaluate_sample(request, record, pipeline, prediction, rate)
                    row = {**identity, "session_id": session_id, **result}
                    append_prediction(file, row)
                    session["new_predictions"] += 1
                    if monitor is not None:
                        monitor.observe()
                    bar.update()
        finally:
            if monitor is not None:
                monitor.observe()
                metadata["peak_rss_bytes"] = max(metadata.get("peak_rss_bytes") or 0, monitor.peak)
            write_json(meta_path, metadata)


def evaluate_suite(
    suite,
    *,
    loader,
    split,
    output,
    config_path,
    sample_ids=None,
    experiments=None,
    history_description=None,
    resume=False,
    progress=None,
    frontier_dir=None,
    frontier_only=False,
    no_frontier=False,
):
    if frontier_only and (experiments or no_frontier) or no_frontier and frontier_dir:
        raise ValueError("Incompatible experiment and frontier options")
    selected = [] if frontier_only else suite.experiments(experiments)
    if any(p.name in {"frontier", "always-escalate", *VARIANTS} for p in selected):
        raise ValueError("Pipeline name reserved for references")
    if not no_frontier and not frontier_dir and not suite.frontier_reference and suite.frontier:
        default_dir = suite.frontier.directory / split.value
        if (default_dir / "run.json").exists():
            frontier_dir = default_dir
    if frontier_only and not (frontier_dir or suite.frontier_reference):
        raise ValueError("No saved frontier references found")
    if resume:
        if not (output / "run.json").is_file():
            raise ValueError("Cannot resume without run.json")
    else:
        output.mkdir(parents=True, exist_ok=False)
    progress = sys.stderr.isatty() if progress is None else progress
    with ExitStack() as resources:
        lock = resources.enter_context((output / ".lock").open("a"))
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError("Another evaluation is writing to this output") from exc
        temporary = resources.enter_context(TemporaryDirectory(prefix="ci-triage-eval-"))
        snapshot = Snapshot(Path(temporary) / "samples.sqlite")
        resources.callback(snapshot.close)
        manifest = loader.dataset_dir / "splits" / f"{split.value}_manifest.jsonl"
        manifest_hash = file_hash(manifest)
        start = perf_counter()
        snapshot.prepare(loader, split, sample_ids, suite.seed)
        preparation_ms = (perf_counter() - start) * 1000
        if file_hash(manifest) != manifest_hash:
            raise ValueError("Frozen manifest changed during preparation")
        identities = snapshot.identities()
        references, reference_info = {}, None
        if frontier_dir:
            references, reference_info = read_frontier(frontier_dir, split, identities)
        elif suite.frontier_reference and not no_frontier:
            bundle = FrontierReference.model_validate_json(suite.frontier_reference.read_bytes())
            references["frontier"] = bundle.select(identities)
            reference_info = {
                "sha256": file_hash(suite.frontier_reference),
                "model": bundle.model.model_dump(),
                "prompt_version": bundle.prompt_version,
            }
        start = perf_counter()
        reproducibility = provenance(selected)
        provenance_ms = (perf_counter() - start) * 1000
        signature = {
            "schema_version": 3,
            "config": suite.model_dump(mode="json"),
            "config_file_sha256": file_hash(config_path),
            "split": split.value,
            "manifest_sha256": manifest_hash,
            "dataset_fingerprint": snapshot.fingerprint,
            "experiments": [p.name for p in selected] + list(references),
            "reproducibility": {k: v for k, v in reproducibility.items() if k not in {"git_commit", "git_status"}},
            "frontier_reference": reference_info,
        }
        signature_hash = digest(canonical(signature).encode())
        if resume:
            metadata = json.loads((output / "run.json").read_text())
            if metadata.get("resume_signature") != signature_hash:
                raise ValueError("Cannot resume: data, history, configuration, code, environment or model changed")
        else:
            metadata = {
                **signature,
                "created_at": datetime.now(UTC).isoformat(),
                "resume_signature": signature_hash,
                "config_path": str(config_path.resolve()),
                "dataset_dir": str(loader.dataset_dir),
                "sample_ids": [row["sampleId"] for row in identities],
                "sample_ids_filter": sample_ids,
                "history": history_description,
                "reproducibility": reproducibility,
                "sessions": [],
                "frontier_sample_ids": list(next(iter(references.values()), {})),
            }
        session_id = str(uuid4())
        metadata["sessions"].append(
            {
                "id": session_id,
                "started_at": datetime.now(UTC).isoformat(),
                "preparation_ms": preparation_ms,
                "provenance_ms": provenance_ms,
            }
        )
        metadata.update(status="running")
        metadata.pop("error", None)
        write_json(output / "run.json", metadata)
        try:
            for spec in selected:
                run_pipeline(
                    spec,
                    snapshot,
                    output / "end_to_end" / spec.name,
                    session_id,
                    suite.local_fix_success_rate,
                    progress,
                )
            for name, reference in references.items():
                run_pipeline(
                    None,
                    snapshot,
                    output / "end_to_end" / name,
                    session_id,
                    suite.local_fix_success_rate,
                    progress,
                    reference,
                )
            if file_hash(manifest) != manifest_hash:
                raise ValueError("Frozen manifest changed during evaluation")
            comparison = regenerate(output, _locked=True)
            total_errors = sum(r["failed"] for r in comparison if r["group"] == "all")
            metadata.update(status="completed_with_errors" if total_errors else "completed", sample_errors=total_errors)
        except BaseException as exc:
            metadata.update(
                status="interrupted" if isinstance(exc, KeyboardInterrupt) else "failed",
                error=f"{type(exc).__name__}: {exc}",
            )
            raise
        finally:
            metadata["finished_at"] = datetime.now(UTC).isoformat()
            write_json(output / "run.json", metadata)
    return comparison


def add_dataset_args(parser):
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--dataset-dir", type=Path, default=DATASETS_DIR / "failed_gh_ci")
    parser.add_argument("--split", choices=[s.value for s in Split], required=True)
    parser.add_argument("--sample-ids", type=Path, help="JSON array of IDs; filters before reading logs")
    parser.add_argument("--frontier-dir", type=Path, help="Override the split-specific reference directory")
    parser.add_argument("--progress", action=argparse.BooleanOptionalAction, default=None)
    history = parser.add_mutually_exclusive_group(required=True)
    history.add_argument("--assume-first-triage", action="store_true")
    history.add_argument("--history", type=Path)


def dataset_inputs(args, parser):
    histories = json.loads(args.history.read_text()) if args.history else None
    if histories is not None and not isinstance(histories, dict):
        parser.error("--history must contain an object keyed by sampleId")
    ids = json.loads(args.sample_ids.read_text()) if args.sample_ids else None
    if ids is not None and (not isinstance(ids, list) or not ids or any(not isinstance(s, str) or not s for s in ids)):
        parser.error("--sample-ids must contain a nonempty JSON array of nonempty strings")
    loader = Dataloader(
        args.dataset_dir,
        assume_first_triage=args.assume_first_triage,
        history_provider=(lambda sid: histories[sid]) if histories is not None else None,
    )
    return loader, ids


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    add_dataset_args(parser)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--experiment", action="append", help="Pipeline name; repeatable")
    parser.add_argument("--resume", action="store_true", help="Reuse saved predictions after verifying compatibility")
    parser.add_argument("--frontier-only", action="store_true", help="Score saved references without local pipelines")
    parser.add_argument("--no-frontier", action="store_true", help="Ignore saved references")
    args = parser.parse_args()
    loader, ids = dataset_inputs(args, parser)
    rows = evaluate_suite(
        Suite.read(args.config),
        loader=loader,
        split=Split(args.split),
        output=args.output,
        config_path=args.config,
        sample_ids=ids,
        experiments=args.experiment,
        frontier_dir=args.frontier_dir,
        frontier_only=args.frontier_only,
        no_frontier=args.no_frontier,
        resume=args.resume,
        progress=args.progress,
        history_description={
            "mode": "provided" if args.history else "synthetic_first_triage",
            "sha256": file_hash(args.history) if args.history else None,
        },
    )
    print_table(rows)
    if any(row.get("failed") for row in rows):
        raise SystemExit(2)


if __name__ == "__main__":
    main()
