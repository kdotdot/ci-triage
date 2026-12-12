"""Pure scoring functions. Failures are explicit; undefined rates are null."""

from collections import Counter
from statistics import mean

import numpy as np
from pydantic import BaseModel, ConfigDict, Field
from sklearn.metrics import classification_report, confusion_matrix

from ci_triage.contracts import Cause

LABELS = [cause.value for cause in Cause]
HUMAN_REVIEWED = {"verified", "corrected"}
REAL = {"test", "type", "build"}


class CompressionMetrics(BaseModel):
    model_config = ConfigDict(frozen=True)
    # Absolute metrics
    raw_tokens: int = Field(ge=0)
    processed_tokens: int = Field(ge=0)
    raw_lines: int = Field(ge=0)
    processed_lines: int = Field(ge=0)
    raw_chars: int = Field(ge=0)
    processed_chars: int = Field(ge=0)

    # Token compression
    compression_ratio: float | None
    token_reduction_rate: float | None
    token_retention_rate: float | None

    # Line compression
    line_reduction_rate: float | None
    line_retention_rate: float | None

    # Character compression
    character_reduction_rate: float | None

    # Token budget
    max_tokens: int = Field(gt=0)
    budget_utilization: float = Field(ge=0)
    remaining_tokens: int
    within_budget: bool


def ratio(a, b):
    return a / b if b else None


def reduction(original: int, processed: int) -> float | None:
    return 1.0 - processed / original if original else None


def make_compression_metrics(
    raw_log: str,
    processed_log: str,
    raw_tokens: int,
    processed_tokens: int,
    max_tokens: int = 4096,
) -> CompressionMetrics:
    if max_tokens <= 0:
        raise ValueError("max_tokens must be greater than 0")

    raw_lines = len(raw_log.splitlines())
    processed_lines = len(processed_log.splitlines())

    raw_chars = len(raw_log)
    processed_chars = len(processed_log)

    return CompressionMetrics(
        raw_tokens=raw_tokens,
        processed_tokens=processed_tokens,
        raw_lines=raw_lines,
        processed_lines=processed_lines,
        raw_chars=raw_chars,
        processed_chars=processed_chars,
        compression_ratio=ratio(raw_tokens, processed_tokens),
        token_reduction_rate=reduction(raw_tokens, processed_tokens),
        token_retention_rate=ratio(processed_tokens, raw_tokens),
        line_reduction_rate=reduction(raw_lines, processed_lines),
        line_retention_rate=ratio(processed_lines, raw_lines),
        character_reduction_rate=reduction(raw_chars, processed_chars),
        max_tokens=max_tokens,
        budget_utilization=processed_tokens / max_tokens,
        remaining_tokens=max_tokens - processed_tokens,
        within_budget=processed_tokens <= max_tokens,
    )


def average(values):
    values = [value for value in values if value is not None]
    return mean(values) if values else None


def evidence_scores(expected, actual):
    expected, actual = set(expected), set(actual)
    overlap = len(expected & actual)
    return {
        "evidence_precision": (ratio(overlap, len(actual)) or 0.0) if expected else None,
        "evidence_recall": ratio(overlap, len(expected)),
        "evidence_f1": 2 * overlap / (len(actual) + len(expected)) if expected else None,
    }


def diagnosis_summary(rows):
    if not rows:
        return {"samples": 0}
    truth = [r["expected_cause"] for r in rows]
    predicted = [r["predicted_cause"] for r in rows]
    accepted = [r for r in rows if r["predicted_cause"] != "unknown"]
    report = classification_report(truth, predicted, labels=LABELS, zero_division=0, output_dict=True)
    supported = [c for c in LABELS if c in truth]
    evidence = [r for r in rows if r["expected_evidence"]]
    return {
        "samples": len(rows),
        "accuracy": sum(t == p for t, p in zip(truth, predicted, strict=True)) / len(rows),
        "macro_f1_all_labels": report["macro avg"]["f1-score"],
        "macro_f1_supported_labels": mean(report[c]["f1-score"] for c in supported),
        "coverage": len(accepted) / len(rows),
        "selective_accuracy": ratio(sum(r["expected_cause"] == r["predicted_cause"] for r in accepted), len(accepted)),
        "classification_report": report,
        "confusion_labels": LABELS,
        "confusion_matrix": confusion_matrix(truth, predicted, labels=LABELS).tolist(),
        "evidence_samples": len(evidence),
        **{key: average(r[key] for r in evidence) for key in ("evidence_precision", "evidence_recall", "evidence_f1")},
        "evidence_f1_correct_cause": average(
            r["evidence_f1"] for r in evidence if r["expected_cause"] == r["predicted_cause"]
        ),
    }


def rescore(row, local_fix_success_rate=None):
    """Recompute derived metrics from saved predictions, without inference or source logs."""
    row = dict(row)
    if row["status"] != "ok":
        return row
    if "selected_lines" in row:
        row["compression_evidence_recall"] = ratio(
            len(set(row["expected_evidence"]) & set(row["selected_lines"])), len(row["expected_evidence"])
        )
    row.update(evidence_scores(row["expected_evidence"], row["predicted_evidence"]))
    action = row["predicted_action"]
    row["action_matches_reference"] = action == row["expected_action"]
    base = {"retry": 0.15, "local-fix": 0.15, "escalate": 1.20, "needs-human": 4.0}[action]
    if action == "retry" and row["expected_cause"] in REAL:
        base += 3.0
    row["cost_min_eur"] = base
    row["cost_max_eur"] = base + (1.0 if action == "local-fix" else 0.0)
    row["cost_scenario_eur"] = (
        base
        if action != "local-fix"
        else base + 1 - local_fix_success_rate
        if local_fix_success_rate is not None
        else None
    )
    row["retry_guard_violation"] = action == "retry" and row.get("previous_same_sha_action") == "retry"
    row["eligibility_violation"] = (
        action == "retry"
        and row["predicted_cause"] not in {"infra", "flaky"}
        or action == "local-fix"
        and row["predicted_cause"] != "lint"
    )
    return row


def score(outcome, request, record, local_fix_success_rate=None):
    diagnosis = outcome.diagnosis
    history = [a for a in request.previous_attempts if a.head_sha == request.head_sha]
    return rescore(
        {
            **outcome.details,
            "status": "ok",
            "expected_cause": record.annotation.cause.value,
            "expected_action": record.annotation.action.value,
            "expected_evidence": record.annotation.evidenceLines,
            "predicted_cause": diagnosis.cause.value,
            "confidence": diagnosis.confidence,
            "predicted_evidence": diagnosis.evidence_lines,
            "predicted_root_cause": diagnosis.root_cause,
            "predicted_action": outcome.action.value,
            "previous_same_sha_action": history[-1].action.value if history else None,
        },
        local_fix_success_rate,
    )


def summarize(rows):
    successful = [r for r in rows if r["status"] == "ok"]
    report = {
        "samples": len(rows),
        "successful": len(successful),
        "failed": len(rows) - len(successful),
        "error_rate": ratio(len(rows) - len(successful), len(rows)),
        "errors": dict(Counter(r["error_type"] for r in rows if r["status"] == "error")),
    }
    times = [r["latency_ms"] for r in successful if r.get("latency_ms") is not None]
    report["latency_ms"] = {
        "scope": "successful pipeline calls; excludes loading, initialization and scoring",
        "mean": average(times),
        "p50": float(np.percentile(times, 50)) if times else None,
        "p95": float(np.percentile(times, 95)) if times else None,
        "max": max(times) if times else None,
    }
    report["phase_ms"] = {}
    for key in ("compression_ms", "diagnosis_ms", "decision_ms", "evaluation_overhead_ms", "scoring_ms", "remote_ms"):
        values = [r[key] for r in successful if key in r]
        if values:
            report["phase_ms"][key] = {"mean": average(values), "p95": float(np.percentile(values, 95))}
    if any("usage" in r for r in rows):
        # A malformed response can still be billed. Include all attempts.
        attempts = [r for r in rows if r.get("error_type") != "log_token_limit"]
        report["api"] = {"attempts": len(attempts)}
        for key in ("cost", "prompt_tokens", "completion_tokens"):
            values = [r["usage"][key] for r in attempts if r.get("usage", {}).get(key) is not None]
            report["api"][key] = sum(values) if len(values) == len(attempts) else None
            report["api"][f"{key}_known"] = len(values)
            report["api"][f"{key}_subtotal"] = sum(values) if values else None
    compressed = [r for r in successful if "compression" in r]
    if compressed:
        raw = sum(r["compression"]["raw_tokens"] for r in compressed)
        processed = sum(r["compression"]["processed_tokens"] for r in compressed)
        report["compression"] = {
            "samples": len(compressed),
            "raw_tokens": raw,
            "processed_tokens": processed,
            "micro_token_reduction": 1 - processed / raw if raw else None,
            "macro_token_reduction": average(r["compression"]["token_reduction_rate"] for r in compressed),
            "macro_line_retention": average(r["compression"]["line_retention_rate"] for r in compressed),
            "macro_character_reduction": average(r["compression"]["character_reduction_rate"] for r in compressed),
            "within_budget_rate": mean(r["compression"]["within_budget"] for r in compressed),
            "empty_outputs": sum(not r["selected_lines"] for r in compressed),
            "evidence_samples": sum(bool(r["expected_evidence"]) for r in compressed),
            "evidence_recall": average(r["compression_evidence_recall"] for r in compressed),
        }
    diagnosed = [r for r in successful if "predicted_cause" in r]
    report["diagnosis"] = diagnosis_summary(diagnosed)
    decided = [r for r in successful if "predicted_action" in r]
    if decided:
        real = [r for r in decided if r["expected_cause"] in REAL]
        false_retries = sum(r["predicted_action"] == "retry" for r in real)
        rate = ratio(false_retries, len(real))
        scenario = [r["cost_scenario_eur"] for r in decided]
        report["decision"] = {
            "samples": len(decided),
            "action_counts": dict(Counter(r["predicted_action"] for r in decided)),
            "action_rates": {
                a: sum(r["predicted_action"] == a for r in decided) / len(decided)
                for a in ("retry", "local-fix", "escalate", "needs-human")
            },
            "reference_action_agreement": mean(r["action_matches_reference"] for r in decided),
            "real_failures_evaluated": len(real),
            "real_failures_attempted": sum(r["expected_cause"] in REAL for r in rows),
            "false_retries": false_retries,
            "real_failure_retry_rate": rate,
            "empirical_retry_constraint_met": rate <= 0.03 if rate is not None and not report["failed"] else None,
            "retry_guard_violations": sum(r["retry_guard_violation"] for r in decided),
            "eligibility_violations": sum(r["eligibility_violation"] for r in decided),
            "cost_min_per_100_eur": 100 * mean(r["cost_min_eur"] for r in decided),
            "cost_max_per_100_eur": 100 * mean(r["cost_max_eur"] for r in decided),
            "cost_scenario_per_100_eur": 100 * mean(scenario) if all(v is not None for v in scenario) else None,
            "always_escalate_per_100_eur": 120.0,
        }
    return report


def group_rows(rows):
    return {
        "all": rows,
        "human_reviewed": [r for r in rows if r["reviewStatus"] in HUMAN_REVIEWED],
        "unreviewed": [r for r in rows if r["reviewStatus"] == "unreviewed"],
    }


def report_groups(rows):
    return {group: summarize(items) for group, items in group_rows(rows).items()}


def compare_frontier(experiments):
    """Measure changes on a single common set of successful requests per group."""
    baseline = "identity-frontier"
    indexed = {name: {r["sampleId"]: r for r in rows} for name, rows in experiments.items()}
    comparison = []
    for group, rows in group_rows(experiments[baseline]).items():
        valid = [
            r["sampleId"] for r in rows if all(by_id[r["sampleId"]]["status"] == "ok" for by_id in indexed.values())
        ]
        ids = [sid for sid in valid if len({by_id[sid]["response_model"] for by_id in indexed.values()}) == 1]
        control = [indexed[baseline][sid] for sid in ids]
        reference = diagnosis_summary(control)
        for name, by_id in indexed.items():
            if name == baseline:
                continue
            candidate = [by_id[sid] for sid in ids]
            scores = diagnosis_summary(candidate)
            pairs = list(zip(control, candidate, strict=True))
            outcomes = [
                (a["predicted_cause"] == a["expected_cause"], b["predicted_cause"] == b["expected_cause"])
                for a, b in pairs
            ]
            result = {
                "baseline": baseline,
                "experiment": name,
                "group": group,
                "samples": len(rows),
                "paired": len(ids),
                "excluded": len(rows) - len(ids),
                "model_mismatches": len(valid) - len(ids),
                "delta_accuracy": scores["accuracy"] - reference["accuracy"] if ids else None,
                "delta_macro_f1": scores["macro_f1_all_labels"] - reference["macro_f1_all_labels"] if ids else None,
                "cause_agreement": average(a["predicted_cause"] == b["predicted_cause"] for a, b in pairs),
                "action_agreement": average(a["predicted_action"] == b["predicted_action"] for a, b in pairs),
                "correct_to_incorrect": outcomes.count((True, False)),
                "incorrect_to_correct": outcomes.count((False, True)),
            }
            for key, label in (("prompt_tokens", "prompt_tokens"), ("cost", "api_credits")):
                known = [(a["usage"][key], b["usage"][key]) for a, b in pairs]
                known = [(a, b) for a, b in known if a is not None and b is not None]
                result[f"{label}_pairs"] = len(known)
                result[f"{label}_saved"] = sum(a - b for a, b in known) if known else None
                result[f"{label}_reduction"] = reduction(sum(a for a, _ in known), sum(b for _, b in known))
            comparison.append(result)
    return comparison
