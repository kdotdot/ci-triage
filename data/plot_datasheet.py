#!/usr/bin/env python3
"""Generate descriptive charts from the materialized dataset's split audit."""

import argparse
import json
import os
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset-dir", type=Path, help="Default: $DATASETS_DIR/failed_gh_ci")
    parser.add_argument("--split-audit", type=Path, help="Override the split audit JSON path")
    parser.add_argument(
        "--output-dir", type=Path, default=Path(__file__).resolve().parent / "figures"
    )
    args = parser.parse_args()
    if args.split_audit:
        audit_path = args.split_audit.expanduser()
    else:
        dataset = args.dataset_dir
        if dataset is None:
            if not os.environ.get("DATASETS_DIR"):
                parser.error("Set DATASETS_DIR or supply --dataset-dir or --split-audit")
            dataset = Path(os.environ["DATASETS_DIR"]).expanduser() / "failed_gh_ci"
        audit_path = dataset.expanduser() / "splits" / "split-audit.json"
    audit = json.loads(audit_path.read_text(encoding="utf-8"))
    output = args.output_dir.expanduser()
    output.mkdir(parents=True, exist_ok=True)
    n = sum(audit["splits"][part]["samples"] for part in ("train", "eval"))
    for key, title, filename in (
        ("cause", "Distribución por causa", "causes.png"),
        ("action", "Distribución por acción", "actions.png"),
    ):
        rows = sorted(
            audit["distributions"][key].items(), key=lambda item: (-item[1]["total"], item[0])
        )
        if sum(d["total"] for _, d in rows) != n or any(
            d["train"] + d["eval"] != d["total"] for _, d in rows
        ):
            raise ValueError(f"Inconsistent totals for {key}")
        labels = [k for k, _ in rows]
        train = [d["train"] for _, d in rows]
        evaluation = [d["eval"] for _, d in rows]
        fig, ax = plt.subplots(
            figsize=(7.4, max(2.6, len(rows) * 0.48 + 1.4)), layout="constrained"
        )
        ax.barh(labels, train, label="TRAIN")
        ax.barh(labels, evaluation, left=train, label="EVAL")
        largest = max(d["total"] for _, d in rows)
        ax.set_xlim(0, largest * 1.28)
        for i, (_, d) in enumerate(rows):
            ax.text(
                d["total"] + largest * 0.015,
                i,
                f"{d['total']} ({100 * d['total'] / n:.1f} %)",
                va="center",
                fontsize=9,
            )
        ax.invert_yaxis()
        ax.set_title(f"{title} · n={n}", loc="left", fontweight="bold", pad=12)
        ax.set_xlabel("Número de muestras")
        ax.spines[["top", "right", "left"]].set_visible(False)
        ax.tick_params(axis="y", length=0)
        ax.set_axisbelow(True)
        ax.grid(axis="x", alpha=0.2)
        ax.legend(loc="lower right", frameon=False)
        fig.savefig(output / filename, dpi=180, bbox_inches="tight", facecolor="white")
        plt.close(fig)
        print(output / filename)


if __name__ == "__main__":
    main()
