"""Shared CLI, experiment construction, provenance and result persistence."""

import argparse
import csv
import hashlib
import importlib
import importlib.metadata
import inspect
import json
import os
import platform
import random
import subprocess
import sys
from contextlib import ExitStack
from datetime import UTC, datetime
from pathlib import Path
from string import Template
from time import perf_counter

import numpy as np

from ci_triage.configuration.factory import close_components, describe_pipeline
from ci_triage.configuration.loader import is_config_path
from ci_triage.loader import Dataloader
from ci_triage.models import Split
from ci_triage.paths import DATASETS_DIR, MODELS_DIR

from .config import STAGES, ConfiguredPipeline, Suite
from .metrics import report_groups, score

# Source checkout used for experiment provenance, not runtime asset defaults.
PROJECT_ROOT = Path(__file__).resolve().parents[1]


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def digest(value):
    return hashlib.sha256(value).hexdigest()


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")


def seed_everything(seed):
    random.seed(seed)
    np.random.seed(seed)
    # Do not import a GPU runtime for deterministic rules experiments.
    if "torch" in sys.modules:
        sys.modules["torch"].manual_seed(seed)


def file_hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def provenance(specs, config_path):
    sources = {}
    for directory in (PROJECT_ROOT / "src", PROJECT_ROOT / "evaluation"):
        for path in sorted(directory.rglob("*.py")):
            if "results" not in path.relative_to(PROJECT_ROOT).parts:
                sources[str(path.relative_to(PROJECT_ROOT))] = file_hash(path)
    artifacts = {}
    pipelines = {}
    variables = {
        **os.environ,
        "PROJECT_ROOT": str(PROJECT_ROOT),
        "MODELS_DIR": str(MODELS_DIR),
        "DATASETS_DIR": str(DATASETS_DIR),
    }
    seen = set()
    for spec in specs:
        key = canonical(spec.model_dump(mode="json"))
        if key in seen:
            continue
        seen.add(key)
        if isinstance(spec, ConfiguredPipeline):
            description = describe_pipeline(spec.config, check_resources=True)
            pipelines[spec.name] = {
                "source": spec.source,
                "declared_config": spec.config.model_dump(mode="json"),
                **description,
            }
            if is_config_path(spec.source):
                pipelines[spec.name]["config_file_sha256"] = file_hash(Path(spec.source))
            for resource in description["resources"].values():
                path = Path(resource["path"])
                for item in sorted(path.rglob("*")) if path.is_dir() else [path]:
                    if item.is_file() and str(item) not in artifacts:
                        artifacts[str(item)] = file_hash(item)
            continue
        module, name = spec.factory.split(":", 1)
        factory = getattr(importlib.import_module(module), name)
        path = inspect.getsourcefile(factory)
        if path:
            sources[str(Path(path).resolve())] = file_hash(Path(path))
        for value in spec.artifacts:
            path = Path(Template(value).substitute(variables)).expanduser()
            if not path.is_absolute():
                path = config_path.parent / path
            path = path.resolve()
            if not path.exists():
                raise FileNotFoundError(f"Declared artifact not found: {path}")
            for item in sorted(path.rglob("*")) if path.is_dir() else [path]:
                if item.is_file():
                    if str(item) not in artifacts:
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


def evaluate_suite(
    suite,
    *,
    loader,
    split,
    output,
    config_path,
    stages=STAGES,
    sample_ids=None,
    experiments=None,
    history_description=None,
):
    selected = suite.experiments(stages)
    if experiments is not None:
        available = {f"{stage}/{name}" for stage, name, _ in selected}
        if set(experiments) - available:
            raise ValueError(f"Unknown experiments: {set(experiments) - available}")
        selected = [(s, n, c) for s, n, c in selected if f"{s}/{n}" in experiments]
    if not selected:
        raise ValueError("Empty experiment selection")
    if sample_ids is not None and (not sample_ids or len(sample_ids) != len(set(sample_ids))):
        raise ValueError("sample_ids must be nonempty and unique")
    wanted = set(sample_ids) if sample_ids is not None else None
    manifest = loader.dataset_dir / "splits" / f"{split.value}_manifest.jsonl"
    manifest_hash = file_hash(manifest)
    seed_everything(suite.seed)
    metadata = {
        "schema_version": 2,
        "created_at": datetime.now(UTC).isoformat(),
        "status": "running",
        "config": suite.model_dump(mode="json"),
        "config_path": str(config_path.resolve()),
        "config_file_sha256": file_hash(config_path),
        "split": split.value,
        "manifest_sha256": manifest_hash,
        "dataset_dir": str(loader.dataset_dir),
        "sample_ids_filter": sample_ids,
        "history": history_description,
        "experiments": [f"{s}/{n}" for s, n, _ in selected],
        "reproducibility": provenance(
            [spec for _, _, components in selected for spec in suite.dependencies(components)], config_path
        ),
    }
    output.mkdir(parents=True, exist_ok=False)
    write_json(output / "run.json", metadata)
    comparison = []
    expected_fingerprint = None
    total_errors = 0
    try:
        for stage, name, specs in selected:
            with ExitStack() as resources:
                seed_everything(suite.seed)
                start = perf_counter()
                components = suite.build(specs)  # Fresh components per experiment, no cross-experiment state.
                resources.callback(close_components, *components.values())
                initialization_ms = (perf_counter() - start) * 1000
                evaluator = importlib.import_module(f"evaluation.{stage}").evaluate
                rows = []
                dataset_fingerprint = hashlib.sha256()
                found = set()
                for request, record in loader.iter_samples(split):
                    if wanted is not None and record.sampleId not in wanted:
                        continue
                    found.add(record.sampleId)
                    sample_seed = int(digest(f"{suite.seed}:{record.sampleId}".encode())[:8], 16)
                    seed_everything(sample_seed)
                    identity = {
                        "sampleId": record.sampleId,
                        "reviewStatus": record.reviewStatus.value,
                        "log_sha256": digest(request.log.encode("utf-8")),
                        "request_sha256": digest(canonical(request.model_dump(mode="json", by_alias=True)).encode()),
                        "annotation_sha256": digest(canonical(record.model_dump(mode="json")).encode()),
                    }
                    dataset_fingerprint.update(canonical(identity).encode() + b"\n")
                    row = {
                        **identity,
                        "seed": sample_seed,
                        "expected_cause": record.annotation.cause.value,
                        "expected_action": record.annotation.action.value,
                        "expected_evidence": record.annotation.evidenceLines,
                        "expected_root_cause": record.annotation.rootCause,
                    }
                    start = perf_counter()
                    try:
                        outcome = evaluator(request.model_copy(deep=True), **components)
                        row.update(score(outcome, request, record, suite.local_fix_success_rate), status="ok")
                    except Exception as exc:
                        row.update(
                            status="error",
                            error_type=type(exc).__name__,
                            error=str(exc),
                            failed_call_ms=(perf_counter() - start) * 1000,
                        )
                    rows.append(row)
                if wanted is not None and found != wanted:
                    raise ValueError(f"Samples not present in {split.value}: {sorted(wanted - found)}")
                if not rows:
                    raise ValueError("Empty evaluation selection")
                fingerprint = dataset_fingerprint.hexdigest()
                if expected_fingerprint is not None and fingerprint != expected_fingerprint:
                    raise ValueError("Dataset/history changed between experiments")
                if file_hash(manifest) != manifest_hash:
                    raise ValueError("Frozen manifest changed during evaluation")
                expected_fingerprint = fingerprint
                directory = output / stage / name
                directory.mkdir(parents=True, exist_ok=False)
                with (directory / "predictions.jsonl").open("w", encoding="utf-8") as file:
                    for row in rows:
                        file.write(canonical(row) + "\n")
                metrics = {
                    "schema_version": 2,
                    "stage": stage,
                    "experiment": name,
                    "split": split.value,
                    "input": "pipeline" if stage == "end_to_end" else "compressed_log",
                    "dataset_fingerprint": fingerprint,
                    "initialization_ms": initialization_ms,
                    "components": {k: v.model_dump(mode="json") for k, v in specs.items()},
                    "local_fix_success_rate_assumption": suite.local_fix_success_rate,
                    **report_groups(rows),
                }
                write_json(directory / "metrics.json", metrics)
                all_metrics = metrics["all"]
                total_errors += all_metrics["failed"]
                row = {
                    "stage": stage,
                    "experiment": name,
                    "samples": len(rows),
                    "successful": all_metrics["successful"],
                    "failed": all_metrics["failed"],
                    "accuracy": all_metrics["diagnosis"].get("accuracy"),
                    "macro_f1": all_metrics["diagnosis"].get("macro_f1_all_labels"),
                    "coverage": all_metrics["diagnosis"].get("coverage"),
                    "token_reduction": all_metrics.get("compression", {}).get("micro_token_reduction"),
                    "compression_evidence_recall": all_metrics.get("compression", {}).get("evidence_recall"),
                    "real_failure_retry_rate": all_metrics.get("decision", {}).get("real_failure_retry_rate"),
                    "real_failures_evaluated": all_metrics.get("decision", {}).get("real_failures_evaluated"),
                    "empirical_retry_constraint_met": all_metrics.get("decision", {}).get(
                        "empirical_retry_constraint_met"
                    ),
                    "escalation_rate": all_metrics.get("decision", {}).get("action_rates", {}).get("escalate"),
                    "human_intervention_rate": all_metrics.get("decision", {})
                    .get("action_rates", {})
                    .get("needs-human"),
                    "cost_min_per_100_eur": all_metrics.get("decision", {}).get("cost_min_per_100_eur"),
                    "cost_max_per_100_eur": all_metrics.get("decision", {}).get("cost_max_per_100_eur"),
                    "cost_scenario_per_100_eur": all_metrics.get("decision", {}).get("cost_scenario_per_100_eur"),
                    "p95_ms": all_metrics["latency_ms"]["p95"],
                }
                comparison.append(row)
                print(f"{stage}/{name}: {len(rows)} samples, {row['failed']} errors", flush=True)
        write_json(output / "summary.json", comparison)
        with (output / "summary.csv").open("w", newline="", encoding="utf-8") as file:
            writer = csv.DictWriter(file, fieldnames=list(comparison[0]))
            writer.writeheader()
            writer.writerows(comparison)
        metadata.update(
            status="completed_with_errors" if total_errors else "completed",
            dataset_fingerprint=expected_fingerprint,
            sample_errors=total_errors,
        )
    except Exception as exc:
        metadata.update(status="failed", error=f"{type(exc).__name__}: {exc}")
        raise
    finally:
        metadata["finished_at"] = datetime.now(UTC).isoformat()
        write_json(output / "run.json", metadata)
    return comparison


def main(default_stage=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--stage", choices=[*STAGES, "all"], default=default_stage or "all")
    parser.add_argument("--dataset-dir", type=Path, default=DATASETS_DIR / "failed_gh_ci")
    parser.add_argument("--split", choices=[s.value for s in Split], required=True)
    parser.add_argument("--output", type=Path, required=True, help="New directory; never overwritten")
    parser.add_argument("--sample-ids", type=Path, help="JSON array of IDs within the explicitly chosen split")
    parser.add_argument("--experiment", action="append", help="stage/name from the configured matrix; repeatable")
    history = parser.add_mutually_exclusive_group(required=True)
    history.add_argument("--assume-first-triage", action="store_true", help="Explicit synthetic empty triage history")
    history.add_argument("--history", type=Path, help="JSON mapping sampleId to trusted previousAttempts")
    args = parser.parse_args()
    suite = Suite.read(args.config)
    histories = json.loads(args.history.read_text()) if args.history else None
    if histories is not None and not isinstance(histories, dict):
        parser.error("--history must contain an object keyed by sampleId")
    loader = Dataloader(
        args.dataset_dir,
        assume_first_triage=args.assume_first_triage,
        history_provider=(lambda sid: histories[sid]) if histories is not None else None,
    )
    ids = json.loads(args.sample_ids.read_text()) if args.sample_ids else None
    if ids is not None and (not isinstance(ids, list) or any(not isinstance(s, str) or not s for s in ids)):
        parser.error("--sample-ids must contain a JSON array of nonempty strings")
    result = evaluate_suite(
        suite,
        loader=loader,
        split=Split(args.split),
        output=args.output,
        config_path=args.config,
        stages=STAGES if args.stage == "all" else [args.stage],
        sample_ids=ids,
        experiments=args.experiment,
        history_description={
            "mode": "provided" if args.history else "synthetic_first_triage",
            "sha256": file_hash(args.history) if args.history else None,
        },
    )
    if any(row["failed"] for row in result):
        raise SystemExit(2)


if __name__ == "__main__":
    main()
