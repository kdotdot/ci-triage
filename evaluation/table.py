"""Print a Markdown comparison of saved evaluation runs, without inference.

Usage: uv run --no-sync python -m evaluation.table evaluation/results/flash-lite \
evaluation/results/production_eval > comparison.md

Quality, compression, latency and cost use valid calls only. Macro-F1 includes
all seven causes / all four actions (absent classes score zero). Cost is the
assignment's action cost in EUR, excluding inference/API charges: local-fix
succeeds exactly when the reference is lint + local-fix; other local fixes fail.
Combining runs appends experiments, without pooling samples across runs.
"""

import argparse
import json
from pathlib import Path
from statistics import mean

from sklearn.metrics import f1_score

from ci_triage.contracts import Action

from .metrics import REAL, rescore, summarize
from .storage import read_predictions

COLUMNS = (
    "experimento",
    "split",
    "intentadas",
    "válidas",
    "errores",
    "reducción_tokens",
    "recall_evidencia",
    "diagnosis_accuracy",
    "diagnosis_macro_f1",
    "decision_accuracy",
    "decision_macro_f1",
    "pico_RSS_GB",
    "p95_ms",
    "coste_100",
)


def action_cost(row):
    action = row["predicted_action"]
    cost = {"retry": 0.15, "local-fix": 0.15, "escalate": 1.20, "needs-human": 4.0}[action]
    if action == "retry" and row["expected_cause"] in REAL:
        cost += 3.0
    if action == "local-fix" and (row["expected_cause"], row["expected_action"]) != ("lint", "local-fix"):
        cost += 1.0
    return cost


def run_rows(directory, *, qualify=False):
    run = json.loads((directory / "run.json").read_text(encoding="utf-8"))
    if run.get("schema_version") != 3:
        raise ValueError(f"Unsupported results schema: {directory}")
    rows = []
    for experiment in run["experiments"]:
        folder = directory / "end_to_end" / experiment
        metadata = json.loads((folder / "experiment.json").read_text(encoding="utf-8"))
        predictions = folder / "predictions.jsonl"
        if not predictions.is_file():
            raise FileNotFoundError(predictions)
        saved = [rescore(row) for row in read_predictions(predictions)]
        stats = summarize(saved)
        valid = [row for row in saved if row["status"] == "ok"]
        truth = [row["expected_action"] for row in valid]
        predicted = [row["predicted_action"] for row in valid]
        compression = stats.get("compression", {})
        diagnosis = stats["diagnosis"]
        rss = metadata.get("peak_rss_bytes")
        p95 = (
            stats["phase_ms"].get("remote_ms", {}).get("p95")
            if metadata.get("kind") == "frontier"
            else stats["latency_ms"]["p95"]
        )
        rows.append(
            {
                "experimento": f"{directory.name}/{experiment}" if qualify else experiment,
                "split": run["split"],
                "intentadas": stats["samples"],
                "válidas": stats["successful"],
                "errores": stats["failed"],
                "reducción_tokens": compression.get("micro_token_reduction"),
                "recall_evidencia": compression.get("evidence_recall"),
                "diagnosis_accuracy": diagnosis.get("accuracy"),
                "diagnosis_macro_f1": diagnosis.get("macro_f1_all_labels"),
                "decision_accuracy": mean(a == b for a, b in zip(truth, predicted, strict=True)) if valid else None,
                "decision_macro_f1": float(
                    f1_score(
                        truth,
                        predicted,
                        labels=[action.value for action in Action],
                        average="macro",
                        zero_division=0,
                    )
                )
                if valid
                else None,
                "pico_RSS_GB": rss / 1e9 if rss is not None else None,
                "p95_ms": p95,
                "coste_100": 100 * mean(action_cost(row) for row in valid) if valid else None,
            }
        )
    return rows


def markdown(rows):
    def cell(column, value):
        if value is None:
            return "—"
        if isinstance(value, float):
            digits = 2 if column in {"p95_ms", "coste_100"} else 4
            return f"{value:.{digits}f}"
        return str(value).replace("|", "&#124;").replace("\r", " ").replace("\n", " ")

    lines = ["| " + " | ".join(COLUMNS) + " |", "| " + " | ".join(["---"] * len(COLUMNS)) + " |"]
    lines.extend("| " + " | ".join(cell(column, row[column]) for column in COLUMNS) + " |" for row in rows)
    lines.extend(
        [
            "",
            "Métricas y coste sobre llamadas válidas; intentadas incluye los errores registrados.",
            "Reducción de tokens y recall de evidencia corresponden a la compresión; fracciones, no porcentajes.",
            "La reducción puede ser negativa si el texto procesado ocupa más tokens que el original.",
            "Macro-F1: siete causas y cuatro acciones, incluyendo clases ausentes con F1=0.",
            "p95_ms: ejecución local o llamada remota para frontera. RSS en GB decimales; — indica dato no disponible.",
            "coste_100: euros por 100 llamadas válidas, sin coste de inferencia/API. local-fix cuesta 0,15 € si la",
            "referencia es lint/local-fix y 1,15 € en otro caso; retry sobre test/type/build añade 3 €.",
            "Cada fila conserva las muestras de su ejecución; combinar directorios no empareja ni fusiona muestras.",
        ]
    )
    return "\n".join(lines) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directories", type=Path, nargs="+", help="One or more evaluation/results/<run> directories")
    args = parser.parse_args(argv)
    try:
        rows = [row for directory in args.directories for row in run_rows(directory, qualify=len(args.directories) > 1)]
        if not rows:
            raise ValueError("No experiments found")
    except (OSError, ValueError, KeyError) as exc:
        parser.error(str(exc))
    print(markdown(rows), end="")


if __name__ == "__main__":
    main()
