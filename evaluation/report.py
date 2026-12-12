"""Regenerate tables from saved predictions; never load models or source datasets."""

import argparse
import csv
import fcntl
import json
from pathlib import Path

from .metrics import compare_frontier, report_groups, rescore, summarize
from .reference import VARIANTS
from .storage import read_predictions, write_json


def summary_row(name, group, stats, metadata, complete):
    diagnosis, decision = stats["diagnosis"], stats.get("decision", {})
    memory = metadata.get("peak_rss_bytes")
    p95 = stats["latency_ms"]["p95"]
    local = metadata.get("kind", "local") == "local"
    return {
        "experiment": name,
        "group": group,
        "kind": metadata.get("kind", "local"),
        "complete": complete,
        "samples": stats["samples"],
        "successful": stats["successful"],
        "failed": stats["failed"],
        "accuracy": diagnosis.get("accuracy"),
        "macro_f1": diagnosis.get("macro_f1_all_labels"),
        "coverage": diagnosis.get("coverage"),
        "token_reduction": stats.get("compression", {}).get("micro_token_reduction"),
        "compression_evidence_recall": stats.get("compression", {}).get("evidence_recall"),
        "real_failure_retry_rate": decision.get("real_failure_retry_rate"),
        "real_failures_evaluated": decision.get("real_failures_evaluated"),
        "empirical_retry_constraint_met": decision.get("empirical_retry_constraint_met") if complete else None,
        "escalation_rate": decision.get("action_rates", {}).get("escalate"),
        "human_intervention_rate": decision.get("action_rates", {}).get("needs-human"),
        "cost_min_per_100_eur": decision.get("cost_min_per_100_eur"),
        "cost_max_per_100_eur": decision.get("cost_max_per_100_eur"),
        "cost_scenario_per_100_eur": decision.get("cost_scenario_per_100_eur"),
        "api_credits": stats.get("api", {}).get("cost"),
        "api_credits_known": stats.get("api", {}).get("cost_known"),
        "api_prompt_tokens": stats.get("api", {}).get("prompt_tokens"),
        "api_completion_tokens": stats.get("api", {}).get("completion_tokens"),
        "remote_p95_ms": stats["phase_ms"].get("remote_ms", {}).get("p95"),
        "p95_ms": p95,
        "p95_within_10s": p95 <= 10000 if local and complete and not stats["failed"] and p95 is not None else None,
        "peak_rss_bytes": memory,
        "sampled_rss_within_6gb": memory <= 6_000_000_000 if local and complete and memory is not None else None,
        "timing_sessions": len(metadata.get("sessions", [])),
        "timing_origin": "recorded calls; may span resumed sessions" if local else "not measured locally",
    }


def regenerate(output, *, local_fix_success_rate=None, _locked=False):
    if _locked:
        return _regenerate(output, local_fix_success_rate=local_fix_success_rate)
    with (output / ".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError("Another evaluation/report is writing to this output") from exc
        return _regenerate(output, local_fix_success_rate=local_fix_success_rate)


def _regenerate(output, *, local_fix_success_rate=None):
    if local_fix_success_rate is not None and not 0 <= local_fix_success_rate <= 1:
        raise ValueError("local_fix_success_rate must be between 0 and 1")
    run = json.loads((output / "run.json").read_text())
    if run["schema_version"] != 3:
        raise ValueError("Report regeneration requires schema_version 3")
    rate = local_fix_success_rate if local_fix_success_rate is not None else run["config"]["local_fix_success_rate"]
    comparison = []
    frontier = {}
    reference_ids = set(run.get("frontier_sample_ids", []))
    for name in run["experiments"]:
        directory = output / "end_to_end" / name
        if not (directory / "experiment.json").exists():
            continue
        metadata = json.loads((directory / "experiment.json").read_text())
        rows = [rescore(row, rate) for row in read_predictions(directory / "predictions.jsonl")]
        expected_ids = reference_ids if metadata.get("kind") == "frontier" else set(run["sample_ids"])
        actual_ids = [r["sampleId"] for r in rows]
        if len(set(actual_ids)) != len(actual_ids) or set(actual_ids) - expected_ids:
            raise ValueError(f"Invalid prediction IDs in {directory}")
        complete = set(actual_ids) == expected_ids
        if complete and name in VARIANTS and metadata.get("kind") == "frontier":
            frontier[name] = rows
        groups = report_groups(rows)
        if reference_ids and metadata.get("kind") != "frontier":
            groups["frontier_subset"] = summarize([r for r in rows if r["sampleId"] in reference_ids])
        for stats in groups.values():
            if not complete and "decision" in stats:
                stats["decision"]["empirical_retry_constraint_met"] = None
            if metadata.get("kind") == "frontier":
                stats["latency_ms"]["scope"] = "saved frontier reference; not measured locally"
        metrics = {
            "schema_version": 3,
            "experiment": name,
            "split": run["split"],
            "dataset_fingerprint": run["dataset_fingerprint"],
            "local_fix_success_rate_assumption": rate,
            "complete": complete,
            "expected_samples": len(expected_ids),
            **metadata,
            **groups,
        }
        write_json(directory / "metrics.json", metrics)
        for group, stats in groups.items():
            comparison.append(summary_row(name, group, stats, metadata, complete))
    # This reference requires no model execution and does not claim measured latency.
    comparison.append(
        {
            **dict.fromkeys(comparison[0] if comparison else []),
            "experiment": "always-escalate",
            "group": "analytic",
            "kind": "analytic",
            "complete": True,
            "cost_min_per_100_eur": 120.0,
            "cost_max_per_100_eur": 120.0,
            "cost_scenario_per_100_eur": 120.0,
            "real_failure_retry_rate": 0.0,
            "escalation_rate": 1.0,
            "human_intervention_rate": 0.0,
        }
    )
    if frontier.keys() == VARIANTS.keys():
        write_table(output, "frontier_comparison", compare_frontier(frontier))
    write_table(output, "summary", comparison)
    return comparison


def write_table(output, name, rows):
    write_json(output / f"{name}.json", rows)
    csv_path = output / f"{name}.csv.tmp"
    with csv_path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    csv_path.replace(output / f"{name}.csv")


def print_table(rows):
    print(
        "Pipeline | Grupo | N | Errores | Macro-F1 | €/100 (mín–máx) | Retry real | Reducción tokens | p95 ms | RSS GB"
    )
    for row in rows:
        if row["group"] not in {"all", "analytic", "frontier_subset"}:
            continue

        def number(key, digits=3, row=row):
            value = row.get(key)
            return f"{value:.{digits}f}" if value is not None else "—"

        rss = f"{row['peak_rss_bytes'] / 1e9:.3f}" if row.get("peak_rss_bytes") is not None else "—"
        n = row.get("samples")
        failed = row.get("failed")
        print(
            f"{row['experiment']} | {row['group']} | {n if n is not None else '—'} | "
            f"{failed if failed is not None else '—'} | {number('macro_f1')} | "
            f"{number('cost_min_per_100_eur', 2)}–{number('cost_max_per_100_eur', 2)} | "
            f"{number('real_failure_retry_rate')} | {number('token_reduction')} | {number('p95_ms', 1)} | {rss}"
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--local-fix-success-rate", type=float)
    args = parser.parse_args()
    print_table(regenerate(args.output, local_fix_success_rate=args.local_fix_success_rate))


if __name__ == "__main__":
    main()
