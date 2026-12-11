"""Internal TRAIN split and raw-log diagnosis evaluation (Python >= 3.12)."""

import argparse
import json
from collections import Counter
from pathlib import Path
from time import perf_counter

from sklearn.metrics import classification_report, confusion_matrix
from sklearn.model_selection import StratifiedGroupKFold

from ci_triage.contracts import Cause, FailureAnnotation
from ci_triage.diagnosis.rule_based_diagnoser import RuleBasedDiagnoser
from ci_triage.models import LogLine

LABELS = [cause.value for cause in Cause]
REVIEW_STATUSES = {"unreviewed", "verified", "corrected", "rejected"}
HUMAN_REVIEWED = {"verified", "corrected"}


def read_jsonl(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as file:
        return [json.loads(line) for line in file if line.strip()]


def write_jsonl(path: Path, rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8") as file:
        for row in rows:
            file.write(json.dumps(row, ensure_ascii=False) + "\n")


def write_json(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def get_field(row: dict, key: str):
    value = row
    for part in key.split("."):
        value = value[part]
    return value


def load_samples(args: argparse.Namespace) -> list[dict]:
    samples = []
    seen = set()
    for row in read_jsonl(args.manifest):
        sid = get_field(row, args.id_field)
        group = get_field(row, args.group_field)
        if not isinstance(sid, str) or not sid.strip():
            raise ValueError(f"Invalid sample ID: {sid!r}")
        if sid in seen:
            raise ValueError(f"Duplicate sample ID: {sid}")
        seen.add(sid)
        if not isinstance(group, (str, int)) or isinstance(group, bool) or not str(group).strip():
            raise ValueError(f"Missing or invalid leakage group for {sid}")
        record = get_field(row, args.annotation_field)
        if isinstance(record, str):
            record = json.loads((args.data_root / record).read_text(encoding="utf-8"))
        if not isinstance(record, dict):
            raise ValueError(f"Invalid annotation record for {sid}")
        if record.get("sampleId", sid) != sid:
            raise ValueError(f"Annotation/sample mismatch: {sid}")
        status = record.get("reviewStatus", row.get("reviewStatus"))
        if status not in REVIEW_STATUSES:
            raise ValueError(f"Missing or invalid reviewStatus for {sid}: {status!r}")
        if status == "rejected":
            continue
        annotation = FailureAnnotation.model_validate(record.get("annotation", record))
        log_path = get_field(row, args.log_field)
        if not isinstance(log_path, str) or not (args.data_root / log_path).is_file():
            raise ValueError(f"Log not found for {sid}: {log_path!r}")
        samples.append(
            {
                "sampleId": sid,
                "group": str(group),
                "rawPath": log_path,
                "reviewStatus": status,
                "annotation": annotation.model_dump(mode="json"),
            }
        )
    return samples


def distribution(rows: list[dict]) -> dict:
    return {
        "samples": len(rows),
        "groups": len({r["group"] for r in rows}),
        "causes": dict(Counter(r["annotation"]["cause"] for r in rows)),
        "review_status": dict(Counter(r["reviewStatus"] for r in rows)),
    }


def split_samples(samples: list[dict], seed: int) -> tuple[list[dict], list[dict]]:
    samples = sorted(samples, key=lambda row: row["sampleId"])
    y = [r["annotation"]["cause"] for r in samples]
    groups = [r["group"] for r in samples]
    if len(set(groups)) < 4:
        raise ValueError("At least four independent leakage groups are required")
    totals = Counter(y)
    splitter = StratifiedGroupKFold(n_splits=4, shuffle=True, random_state=seed)
    candidates = []
    for train_idx, eval_idx in splitter.split([[0]] * len(samples), y, groups):
        if not len(train_idx) or not len(eval_idx):
            continue
        counts = Counter(y[i] for i in eval_idx)
        size_error = abs(len(eval_idx) / len(samples) - 0.25)
        class_error = sum(abs(counts[c] / n - 0.25) for c, n in totals.items()) / len(totals)
        # Prefer balanced sample size and per-class holdout fractions; never split a group.
        candidates.append((size_error + class_error, train_idx, eval_idx))
    if not candidates:
        raise ValueError("Could not construct a nonempty grouped split")
    _, train_idx, eval_idx = min(candidates, key=lambda item: item[0])
    dev = [samples[i] for i in train_idx]
    holdout = [samples[i] for i in eval_idx]
    if {r["group"] for r in dev} & {r["group"] for r in holdout}:
        raise RuntimeError("Leakage group overlap")
    return dev, holdout


def split_command(args: argparse.Namespace) -> None:
    samples = load_samples(args)
    dev, holdout = split_samples(samples, args.seed)
    args.output.mkdir(parents=True, exist_ok=False)
    write_jsonl(args.output / "diagnosis_dev.jsonl", dev)
    write_jsonl(args.output / "diagnosis_eval.jsonl", holdout)
    report = {
        "seed": args.seed,
        "group_field": args.group_field,
        "total": distribution(samples),
        "dev": distribution(dev),
        "eval": distribution(holdout),
        "eval_fraction": len(holdout) / len(samples),
        "group_overlap": 0,
        "groups_per_cause": {c: len({r["group"] for r in samples if r["annotation"]["cause"] == c}) for c in LABELS},
    }
    write_json(args.output / "split_report.json", report)
    print(json.dumps(report, indent=2))


def ratio(a: int | float, b: int | float) -> float | None:
    return a / b if b else None


def summarize(rows: list[dict]) -> dict:
    if not rows:
        return {"samples": 0}
    truth = [r["expected_cause"] for r in rows]
    predicted = [r["predicted_cause"] for r in rows]
    accepted = [r for r in rows if r["predicted_cause"] != Cause.UNKNOWN.value]
    correct = sum(t == p for t, p in zip(truth, predicted, strict=True))
    supported = [c for c in LABELS if c in truth]
    report = classification_report(truth, predicted, labels=LABELS, zero_division=0, output_dict=True)
    evidence = [r for r in rows if r["expected_evidence"]]
    correct_evidence = [r for r in evidence if r["expected_cause"] == r["predicted_cause"]]

    def evidence_mean(key: str, subset: list[dict]) -> float | None:
        return ratio(sum(r[key] for r in subset), len(subset))

    return {
        "samples": len(rows),
        "accuracy": correct / len(rows),
        "macro_f1_all_labels": report["macro avg"]["f1-score"],
        "macro_f1_supported_labels": sum(report[c]["f1-score"] for c in supported) / len(supported),
        "coverage": len(accepted) / len(rows),
        "selective_accuracy": ratio(sum(r["expected_cause"] == r["predicted_cause"] for r in accepted), len(accepted)),
        "classification_report": report,
        "confusion_labels": LABELS,
        "confusion_matrix": confusion_matrix(truth, predicted, labels=LABELS).tolist(),
        "evidence_samples": len(evidence),
        "evidence_precision": evidence_mean("evidence_precision", evidence),
        "evidence_recall": evidence_mean("evidence_recall", evidence),
        "evidence_f1": evidence_mean("evidence_f1", evidence),
        "evidence_f1_correct_cause": evidence_mean("evidence_f1", correct_evidence),
        "mean_diagnosis_ms": sum(r["latency_ms"] for r in rows) / len(rows),
    }


def evaluate_command(args: argparse.Namespace) -> None:
    samples = read_jsonl(args.manifest)
    if not samples:
        raise ValueError("Empty evaluation manifest")
    diagnoser = RuleBasedDiagnoser(min_strength=args.min_strength, min_margin=args.min_margin)
    rows = []
    for sample in samples:
        annotation = FailureAnnotation.model_validate(sample["annotation"])
        # Align line numbering with current CompressedLog.text; verify dataset convention.
        with (args.data_root / sample["rawPath"]).open(encoding="utf-8", newline="") as file:
            raw_lines = file.read().splitlines()
        lines = [LogLine(line_number=i, content=line) for i, line in enumerate(raw_lines, 1)]
        expected = set(annotation.evidenceLines)
        if not all(1 <= i <= len(lines) for i in expected):
            raise ValueError(f"Invalid gold evidence for {sample['sampleId']}")
        start = perf_counter()
        diagnosis = diagnoser.diagnose(lines)
        elapsed = (perf_counter() - start) * 1000
        actual = set(diagnosis.evidence_lines)
        if not all(1 <= i <= len(lines) for i in actual):
            raise ValueError(f"Invalid predicted evidence for {sample['sampleId']}")
        overlap = len(actual & expected)
        # Empty reference sets do not establish which evidence is valid; exclude from evidence averages.
        precision = (ratio(overlap, len(actual)) or 0.0) if expected else None
        recall = overlap / len(expected) if expected else None
        f1 = (2 * overlap / (len(actual) + len(expected))) if expected else None
        rows.append(
            {
                "sampleId": sample["sampleId"],
                "group": sample["group"],
                "reviewStatus": sample["reviewStatus"],
                "expected_cause": annotation.cause.value,
                "predicted_cause": diagnosis.cause.value,
                "confidence": diagnosis.confidence,
                "expected_evidence": sorted(expected),
                "predicted_evidence": sorted(actual),
                "expected_root_cause": annotation.rootCause,
                "predicted_root_cause": diagnosis.root_cause,
                "evidence_precision": precision,
                "evidence_recall": recall,
                "evidence_f1": f1,
                "latency_ms": elapsed,
            }
        )
    args.output.mkdir(parents=True, exist_ok=False)
    write_jsonl(args.output / "predictions.jsonl", rows)
    report = {
        "input": "raw_log",
        "min_strength": args.min_strength,
        "min_margin": args.min_margin,
        "all": summarize(rows),
        "human_reviewed": summarize([r for r in rows if r["reviewStatus"] in HUMAN_REVIEWED]),
        "unreviewed": summarize([r for r in rows if r["reviewStatus"] == "unreviewed"]),
    }
    write_json(args.output / "metrics.json", report)
    print(json.dumps(report, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    split = sub.add_parser("split")
    evaluate = sub.add_parser("evaluate")
    for cmd in (split, evaluate):
        cmd.add_argument("--manifest", type=Path, required=True)
        cmd.add_argument("--data-root", type=Path, required=True)
        cmd.add_argument("--output", type=Path, required=True)
    split.add_argument("--group-field", required=True, help="Existing leakage-component field (dotted paths allowed)")
    split.add_argument("--id-field", default="sampleId")
    split.add_argument("--log-field", default="rawPath")
    split.add_argument("--annotation-field", default="annotationPath")
    split.add_argument("--seed", type=int, default=42)
    evaluate.add_argument("--min-strength", type=float, default=0.60)
    evaluate.add_argument("--min-margin", type=float, default=0.15)
    args = parser.parse_args()
    if args.command == "split":
        split_command(args)
    else:
        evaluate_command(args)


if __name__ == "__main__":
    main()
