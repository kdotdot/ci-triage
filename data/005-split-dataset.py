#!/usr/bin/env python3
"""Deterministic, group-disjoint, stratified split of the materialized CI dataset.

Input: failed_gh_ci, produced by 004 --materialize.
Groups use identities, exact hashes, diagnostic families and admitted curation pairs.
Do not use the fingerprinting rules as diagnostic preprocessing rules.
Standard library only. Outputs are frozen in a new directory (no overwrite).
"""

import argparse
import hashlib
import json
import math
import os
import random
import re
import shutil
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

SEED = 42
TRAIN_PERCENT = 75.0
PARTS = ("train", "eval")
TIMESTAMP = re.compile(rb"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z[ \t]?")
ANSI = re.compile(rb"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
SHA = re.compile(r"[0-9a-fA-F]{40}")
DIGEST = re.compile(r"[0-9a-fA-F]{64}")


def compact(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def read_jsonl(path, key):
    rows = {}
    with path.open(encoding="utf-8") as f:
        for number, line in enumerate(f, 1):
            if not line.strip():
                continue
            row = json.loads(line)
            if not isinstance(row, dict) or not isinstance(row.get(key), str) or not row[key]:
                raise ValueError(f"{path}:{number}: invalid {key}")
            if row[key] in rows:
                raise ValueError(f"{path}:{number}: duplicate {key}: {row[key]}")
            rows[row[key]] = row
    return rows


def validate_run_selection(rows):
    """The upstream 002 auditor is the only place where a job is selected."""
    seen = {}
    for sid, row in rows.items():
        repo, run_id = row.get("repo"), row.get("runId")
        if not isinstance(repo, str) or not repo.strip() or type(run_id) is not int or run_id <= 0:
            raise ValueError(
                f"{sid}: missing/invalid repo or runId; check/rematerialize curated dataset"
            )
        for field in ("runAttempt", "jobId"):
            if type(row.get(field)) is not int or row[field] <= 0:
                raise ValueError(
                    f"{sid}: missing/invalid {field}; check/rematerialize curated dataset"
                )
        key = (repo.lower(), run_id)
        if key in seen:
            raise ValueError(
                f"Multiple job-logs for {repo} run {run_id}: {seen[key]} and {sid}; "
                "check/rematerialize curated dataset (one job-log per run)"
            )
        seen[key] = sid
    return len(seen)


def write_jsonl(path, rows):
    with path.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(compact(row) + "\n")


class UnionFind:
    def __init__(self, ids):
        self.parent = {i: i for i in ids}

    def find(self, i):
        while self.parent[i] != i:
            self.parent[i] = self.parent[self.parent[i]]
            i = self.parent[i]
        return i

    def union(self, a, b):
        a, b = self.find(a), self.find(b)
        if a != b:
            self.parent[max(a, b)] = min(a, b)
            return True
        return False


def positive_int(value):
    return type(value) is int and value > 0


def validate_row(row, root):
    sid = row["id"]
    repo = row.get("repo")
    if (
        not isinstance(repo, str)
        or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo)
        or any(p in (".", "..") for p in repo.split("/"))
    ):
        raise ValueError(f"{sid}: invalid repo")
    for key in ("runId", "runAttempt", "jobId"):
        if not positive_int(row.get(key)):
            raise ValueError(f"{sid}: missing/invalid {key}")
    if not isinstance(row.get("headSha"), str) or not SHA.fullmatch(row["headSha"]):
        raise ValueError(
            f"{sid}: missing/invalid full headSha; fix curated dataset before splitting"
        )
    if not isinstance(row.get("sha256"), str) or not DIGEST.fullmatch(row["sha256"]):
        raise ValueError(f"{sid}: missing/invalid raw SHA-256")
    if not isinstance(row.get("rawPath"), str):
        raise ValueError(f"{sid}: missing rawPath")
    raw_path = Path(row["rawPath"])
    if raw_path.is_absolute():
        raise ValueError(f"{sid}: rawPath must be relative to DATASETS_DIR")
    path = (root / raw_path).resolve()
    repo_root = (root / "failed_gh_ci" / "logs" / repo).resolve()
    if (
        not repo_root.is_relative_to(root / "failed_gh_ci" / "logs")
        or not path.is_relative_to(repo_root)
        or not path.is_file()
    ):
        raise ValueError(f"{sid}: missing log or path outside repository: {path}")
    if any(str(issue).startswith("mismatch_") for issue in row.get("validationIssues", [])):
        raise ValueError(f"{sid}: contradictory identities; repair or exclude in audit")
    return path


def fingerprint(path, expected_sha, expected_lines=None, expected_bytes=None):
    """Verify raw SHA-256 and calculate exact normalized SHA-256.

    Fixed normalization for leakage detection only; no approximate similarity.
    Memory O(max line length).
    """
    raw_sha = hashlib.sha256()
    normal_sha = hashlib.sha256()
    count = lines = size = 0
    with path.open("rb") as f:
        for raw in f:
            raw_sha.update(raw)
            lines += 1
            size += len(raw)
            line = TIMESTAMP.sub(b"", ANSI.sub(b"", raw)).strip()
            if not line:
                continue
            normal_sha.update(line + b"\n")
            count += 1
    if raw_sha.hexdigest() != expected_sha.lower():
        raise ValueError(f"{path}: SHA-256 mismatch; check/rematerialize curated dataset")
    if expected_lines is not None and lines != expected_lines:
        raise ValueError(f"{path}: physical line count mismatch")
    if expected_bytes is not None and size != expected_bytes:
        raise ValueError(f"{path}: byte count mismatch")
    if not count:
        raise ValueError(f"{path}: no nonblank normalized content")
    return normal_sha.hexdigest()


CAUSES = ("build", "flaky", "infra", "lint", "test", "type", "unknown")
ACTIONS = ("escalate", "local-fix", "needs-human", "retry")
REVIEW = ("verified", "corrected", "unreviewed")
REAL = {"test", "type", "build"}
# Each dimension has a fixed total weight, independently of its cardinality.
WEIGHTS = {"total": 4, "cause": 2, "action": 2, "causeAction": 3, "repository": 1, "reviewed": 1}


def sha_file(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def read_pairs(path):
    with path.open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def checked_path(root, value, parent):
    if not isinstance(value, str) or Path(value).is_absolute():
        raise ValueError(f"Invalid relative path: {value!r}")
    path = (root / value).resolve()
    if parent.resolve() != parent or not path.is_relative_to(parent) or not path.is_file():
        raise ValueError(f"Missing file or path outside curated directory: {path}")
    return path


def family_labels(rows, families):
    labels = {}
    for fid, family in sorted(families.items()):
        ids = family["sampleIds"]
        members = family["members"]
        if not ids or len(ids) != len(set(ids)) or family["size"] != len(ids):
            raise ValueError(f"{fid}: inconsistent family size")
        if len(members) != len(ids) or set(ids) != {m["sampleId"] for m in members}:
            raise ValueError(f"{fid}: inconsistent family members")
        for member in members:
            sid = member["sampleId"]
            if sid not in rows or sid in labels or rows[sid]["familyId"] != fid:
                raise ValueError(f"{sid}: inconsistent family membership")
            if (
                member["repo"] != rows[sid]["repo"]
                or family["repo"].lower() != member["repo"].lower()
                or family["cause"] != member["cause"]
            ):
                raise ValueError(f"{sid}: inconsistent family repo/cause")
            if (
                member["cause"] not in CAUSES
                or member["action"] not in ACTIONS
                or member["reviewStatus"] not in REVIEW
            ):
                raise ValueError(f"{sid}: invalid labels/review status")
            labels[sid] = member
    if set(labels) != set(rows):
        raise ValueError("Families do not cover the manifest exactly")
    return labels


def load_annotations(root, rows, labels):
    records, hashes, paths = {}, {}, {}
    for sid, row in sorted(rows.items()):
        path = checked_path(root, row.get("annotationPath"), root / "failed_gh_ci" / "annotations")
        raw = path.read_bytes()
        rec = json.loads(raw)
        ann = rec["annotation"]
        if rec["sampleId"] != sid or rec["reviewStatus"] != labels[sid]["reviewStatus"]:
            raise ValueError(
                f"{sid}: annotation/family identity or review status mismatch; rematerialize"
            )
        for key in ("cause", "action", "rootCause", "evidenceLines"):
            if ann[key] != labels[sid][key]:
                raise ValueError(f"{sid}: annotation/family mismatch ({key}); rematerialize")
        evidence = ann["evidenceLines"]
        if (
            not isinstance(evidence, list)
            or len(evidence) > 20
            or any(type(n) is not int or not 1 <= n <= row["lines"] for n in evidence)
            or evidence != sorted(set(evidence))
        ):
            raise ValueError(f"{sid}: invalid evidence line numbers")
        if (
            ann["action"] == "retry"
            and ann["cause"] not in ("infra", "flaky")
            or ann["action"] == "local-fix"
            and ann["cause"] != "lint"
        ):
            raise ValueError(f"{sid}: ineligible cause/action pair")
        records[sid], hashes[sid], paths[sid] = rec, hashlib.sha256(raw).hexdigest(), path
    return records, hashes, paths


def admitted_pairs(rows, pairs, audit):
    """Use exactly the existing curation rule, including the single-signal threshold."""
    if audit["mode"] != "materialized" or audit["selection"]["summary"]["samples"] != len(rows):
        raise ValueError("Expected a materialized curation audit matching the manifest")
    if audit["selection"]["storedPairs"] != len(pairs):
        raise ValueError("Missing or extra pair-scores rows")
    general, single = audit["threshold"], audit["singleSignalThreshold"]
    if not 0 < general <= 1 or not 0 < single <= 1:
        raise ValueError("Invalid curation thresholds")
    seen, accepted = set(), []
    for pair in pairs:
        a, b = pair["sampleIdA"], pair["sampleIdB"]
        key = tuple(sorted((a, b)))
        if a == b or a not in rows or b not in rows or key in seen:
            raise ValueError(f"Invalid/duplicate pair: {a}, {b}")
        seen.add(key)
        mode = pair["signalMode"]
        if mode not in ("both", "root-only", "evidence-only"):
            raise ValueError(f"Invalid signal mode: {mode}")
        required = general if mode == "both" else max(general, single)
        score = pair["similarity"]
        if not 0 <= score <= 1 or not math.isclose(
            pair["requiredThreshold"], required, rel_tol=0, abs_tol=1e-12
        ):
            raise ValueError(f"Invalid similarity or threshold: {key}")
        same = rows[a]["familyId"] == rows[b]["familyId"]
        if (
            pair["familyIdA"] != rows[a]["familyId"]
            or pair["familyIdB"] != rows[b]["familyId"]
            or pair["sameFamily"] != same
        ):
            raise ValueError(f"Inconsistent family reference: {key}")
        if score >= required:
            accepted.append(pair)
        elif same:
            raise ValueError(f"Within-family pair below threshold: {key}")
    if (
        sum(not p["sameFamily"] for p in accepted)
        != audit["selection"]["aboveThresholdCrossFamilyPairs"]
    ):
        raise ValueError("Cross-family pair count disagrees with curation audit")
    return sorted(accepted, key=lambda p: (p["sampleIdA"], p["sampleIdB"]))


def build_groups(rows, pairs, normalized_hashes):
    """All detected leakage links are hard, transitive constraints."""
    uf = UnionFind(rows)
    owners, relations, edges = {}, Counter(), []

    def link(a, b, reason, **extra):
        relations[reason] += 1
        uf.union(a, b)
        edges.append(dict(a=a, b=b, reason=reason, **extra))

    def register(sid, key):
        if key in owners:
            link(sid, owners[key], key[0])
        else:
            owners[key] = sid

    for sid, row in sorted(rows.items()):
        repo = row["repo"].lower()
        for key in [
            ("job", repo, row["jobId"]),
            ("run", repo, row["runId"]),
            ("commit", row["headSha"].lower()),
            ("raw_sha", row["sha256"].lower()),
            ("diagnostic_family", row["familyId"]),
        ]:
            register(sid, key)
        for field, reason in [
            ("relatedGroupId", "related_group"),
            ("exactDuplicateGroupId", "duplicate_group"),
        ]:
            if row.get(field):
                register(sid, (reason, str(row[field]).lower()))
        if sid in normalized_hashes:
            register(sid, ("normalized_sha", normalized_hashes[sid]))
    for pair in pairs:
        if not pair["sameFamily"]:
            link(
                pair["sampleIdA"],
                pair["sampleIdB"],
                "curation_similarity",
                similarity=pair["similarity"],
                requiredThreshold=pair["requiredThreshold"],
                signalMode=pair["signalMode"],
            )
    groups = defaultdict(list)
    for sid in sorted(rows):
        groups[uf.find(sid)].append(sid)
    return dict(groups), edges, dict(relations)


def strata(row, label):
    return [
        ("total", "all"),
        ("cause", label["cause"]),
        ("action", label["action"]),
        ("causeAction", label["cause"] + "/" + label["action"]),
        ("repository", row["repo"]),
        (
            "reviewed",
            "human" if label["reviewStatus"] in ("verified", "corrected") else "unreviewed",
        ),
    ]


def assign_groups(groups, rows, labels, train_percent, seed, protected=()):
    """Greedy largest-first assignment, then deterministic improving moves.

    Soft objective: weighted normalized squared deviation from proportional
    targets plus a penalty for absent label strata that could span both parts.
    Hard constraints: connected components, protected TRAIN IDs, nonempty splits.
    """
    if not 0 < train_percent < 100:
        raise ValueError("train_percent must be strictly between 0 and 100")
    if len(groups) < 2:
        raise ValueError("Fewer than two leakage components: cannot split")
    if set(protected) - set(rows):
        raise ValueError(
            "Protected IDs not in curated manifest; map excluded samples to retained related IDs first"
        )
    protected_groups = {g for g, ids in groups.items() if set(ids).intersection(protected)}
    if len(protected_groups) == len(groups):
        raise ValueError("All components protected in TRAIN; no EVAL possible")
    hist = {
        g: Counter(k for sid in ids for k in strata(rows[sid], labels[sid]))
        for g, ids in groups.items()
    }
    totals = sum(hist.values(), Counter())
    dim_sizes = Counter(k[0] for k in totals)
    targets = {
        k: {"train": n * train_percent / 100, "eval": n * (100 - train_percent) / 100}
        for k, n in totals.items()
    }
    weights = {k: WEIGHTS[k[0]] / dim_sizes[k[0]] for k in totals}
    # Coverage is soft: never break a component to get a missing rare class.
    coverage = {
        k
        for k in totals
        if k[0] in ("cause", "action", "causeAction")
        and sum(k in h for h in hist.values()) >= 2
        and any(k in hist[g] for g in groups if g not in protected_groups)
    }
    counts = {p: Counter() for p in PARTS}
    assigned = {p: set() for p in PARTS}
    rng = random.Random(seed)
    order = sorted(set(groups) - protected_groups)
    rng.shuffle(order)
    order.sort(key=lambda g: -len(groups[g]))

    def error(k, p, n):
        return weights[k] * (
            ((n - targets[k][p]) / totals[k]) ** 2 + (1.0 if k in coverage and n == 0 else 0)
        )

    def delta(g, p, sign=1):
        return sum(
            error(k, p, counts[p][k] + sign * n) - error(k, p, counts[p][k])
            for k, n in hist[g].items()
        )

    def add(g, p):
        assigned[p].add(g)
        counts[p].update(hist[g])

    for g in sorted(protected_groups):
        add(g, "train")
    for i, g in enumerate(order):
        empty = [p for p in PARTS if not assigned[p]]
        choices = empty if len(order) - i == len(empty) else PARTS
        p = min(choices, key=lambda p: (delta(g, p), PARTS.index(p)))
        add(g, p)
    # Move complete components only; reproducible and bounded local search.
    for _ in range(10):
        changed = False
        for p, q in (("train", "eval"), ("eval", "train")):
            for g in sorted(assigned[p]):
                if len(assigned[p]) == 1:
                    break
                if g in protected_groups:
                    continue
                if delta(g, p, -1) + delta(g, q) < -1e-12:
                    assigned[p].remove(g)
                    counts[p].subtract(hist[g])
                    add(g, q)
                    changed = True
        if not changed:
            break
    membership = {sid: p for p in PARTS for g in assigned[p] for sid in groups[g]}
    if (
        set(membership) != set(rows)
        or not all(assigned.values())
        or any(membership[s] != "train" for s in protected)
    ):
        raise RuntimeError("Invalid assignment")
    distributions = {dim: {} for dim in WEIGHTS}
    for k, n in sorted(totals.items()):
        distributions[k[0]][k[1]] = dict(
            total=n, target=targets[k], **{p: counts[p][k] for p in PARTS}
        )
    return membership, assigned, distributions, protected_groups


def check_split(rows, membership, groups, edges):
    if set(rows) != set(membership) or set(membership.values()) != set(PARTS):
        raise RuntimeError("Missing/extra IDs or empty split")
    for members in groups.values():
        if len({membership[sid] for sid in members}) != 1:
            raise RuntimeError("Connected component crosses splits")
    for e in edges:
        if membership[e["a"]] != membership[e["b"]]:
            raise RuntimeError(f"Leakage on {e['reason']}")
    for name, key in [
        ("job", lambda r: (r["repo"].lower(), r["jobId"])),
        ("run", lambda r: (r["repo"].lower(), r["runId"])),
        ("commit", lambda r: r["headSha"].lower()),
        ("raw SHA", lambda r: r["sha256"].lower()),
        ("family", lambda r: r["familyId"]),
    ]:
        seen = {}
        for sid, row in rows.items():
            k, p = key(row), membership[sid]
            if k in seen and seen[k] != p:
                raise RuntimeError(f"{name} crosses splits")
            seen[k] = p


def summarize(
    rows,
    labels,
    membership,
    assigned,
    distributions,
    protected_groups,
    protected,
    seed,
    train_percent,
    groups,
    relations,
):
    warnings = []
    for dim, entries in distributions.items():
        for k, d in entries.items():
            if dim != "total" and (not d["train"] or not d["eval"]):
                warnings.append(
                    f"{dim}/{k}: absent in "
                    + ("TRAIN" if not d["train"] else "EVAL")
                    + "; groups respected."
                )
    if not protected:
        warnings.append(
            "No protected TRAIN IDs supplied. Prior development exposure is not checked."
        )
    warnings.append(
        "PR associations are not retained in the curated manifest; no PR grouping is performed. No raw-data dependency."
    )
    split_stats = {}
    for p in PARTS:
        ids = [sid for sid in sorted(rows) if membership[sid] == p]
        real = sum(labels[s]["cause"] in REAL for s in ids)
        reviewed_real = sum(
            labels[s]["cause"] in REAL and labels[s]["reviewStatus"] != "unreviewed" for s in ids
        )
        split_stats[p] = dict(
            samples=len(ids),
            groups=len(assigned[p]),
            actualPercent=100 * len(ids) / len(rows),
            realFailures=real,
            humanReviewedRealFailures=reviewed_real,
            reviewStatuses=dict(Counter(labels[s]["reviewStatus"] for s in ids)),
        )
    n = split_stats["eval"]["realFailures"]
    bound = 1 - 0.05 ** (1 / n) if n else None
    if n < 99:
        warnings.append(
            f"EVAL contains {n} test/type/build samples (<99). Even zero false retries cannot establish a one-sided 95% upper bound below 3% under independent Bernoulli sampling."
        )
    return dict(
        schemaVersion=5,
        seed=seed,
        trainPercentTarget=train_percent,
        evalPercentTarget=100 - train_percent,
        sourceSamples=len(rows),
        eligible=len(rows),
        sourceRuns=len(rows),
        groups=len(groups),
        largestGroup=max(map(len, groups.values())),
        groupSizeHistogram=dict(sorted(Counter(map(len, groups.values())).items())),
        relations=relations,
        prCoverage={"not_materialized": len(rows)},
        fingerprint=dict(
            algorithm="sha256", raw=True, normalized=True, approximateSimilarity=False
        ),
        curationPairPolicy="all retained cross-family pairs satisfying their recorded curation threshold",
        stratificationWeights=WEIGHTS,
        missingLabelCoveragePenalty=1.0,
        protectedTrainIds=sorted(protected),
        protectedTrainGroups=len(protected_groups),
        protectedTrainSamples=sum(len(groups[g]) for g in protected_groups),
        splits=split_stats,
        distributions=distributions,
        byRepository=distributions["repository"],
        zeroFalseRetryUpper95=bound,
        warnings=warnings,
        leakageChecksPassed=True,
    )


def report_markdown(report):
    out = [
        "# Auditoría del split",
        "",
        f"Muestras: **{report['eligible']}** · Componentes: **{report['groups']}** · Mayor componente: **{report['largestGroup']}**.",
        f"Objetivo TRAIN/EVAL: {report['trainPercentTarget']:g}/{report['evalPercentTarget']:g}. Semilla: {report['seed']}.",
        "",
        "| Split | Muestras | % real | Componentes | Test/type/build | De ellos, revisados |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for p, d in report["splits"].items():
        out.append(
            f"| {p} | {d['samples']} | {d['actualPercent']:.2f} | {d['groups']} | {d['realFailures']} | {d['humanReviewedRealFailures']} |"
        )
    for dim, title in [
        ("cause", "Causa"),
        ("action", "Acción"),
        ("causeAction", "Causa/acción"),
        ("repository", "Repositorio"),
        ("reviewed", "Revisión humana"),
    ]:
        out += [
            "",
            f"## {title}",
            "",
            "| Estrato | Total | TRAIN | EVAL | EVAL objetivo |",
            "|---|---:|---:|---:|---:|",
        ]
        for k, d in report["distributions"][dim].items():
            out.append(
                f"| {k} | {d['total']} | {d['train']} | {d['eval']} | {d['target']['eval']:.2f} |"
            )
    out += ["", "## Relaciones de leakage", "", "| Relación | Enlaces |", "|---|---:|"]
    out += [f"| {k} | {v} |" for k, v in sorted(report["relations"].items())]
    out += [
        "",
        f"Muestras protegidas en TRAIN por componentes: {report['protectedTrainSamples']}.",
        "",
        "Los componentes son indivisibles. Las proporciones y la cobertura de clases son objetivos blandos, no cuotas.",
        "La asignación es heurística; no garantiza el óptimo global. No se recalculan similitudes aproximadas.",
        "No se garantiza independencia causal: la curación compara solo mismo repo/causa; no hay asociaciones PR ni comparaciones con muestras descartadas.",
        "No usar EVAL para modificar componentes ni elegir modelos. Los metadatos retrospectivos y anotaciones no son entradas de inferencia.",
        "",
        "## Advertencias",
        "",
    ] + [f"- {w}" for w in report["warnings"]]
    return "\n".join(out) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--datasets-dir", type=Path, default=os.environ.get("DATASETS_DIR"))
    parser.add_argument("--train-percent", type=float, default=TRAIN_PERCENT)
    parser.add_argument("--seed", type=int, default=SEED)
    parser.add_argument(
        "--protected-train-ids",
        type=Path,
        help="Text file with one retained sampleId per line, used during prior development",
    )
    args = parser.parse_args(argv)
    if not args.datasets_dir:
        parser.error("DATASETS_DIR/--datasets-dir is required")
    if not 0 < args.train_percent < 100:
        parser.error("--train-percent must be strictly between 0 and 100")
    root = Path(args.datasets_dir).expanduser().resolve()
    dataset = root / "failed_gh_ci"
    output = dataset / "splits"
    paths = {
        name: dataset / name
        for name in (
            "manifest.jsonl",
            "teacher-metadata.jsonl",
            "families.jsonl",
            "pair-scores.jsonl",
            "curation-audit.json",
        )
    }
    temp = None
    try:
        if dataset.resolve() != dataset or output.exists() or output.is_symlink():
            raise ValueError(
                "Curated directory must not be a symlink; frozen splits must not exist"
            )
        source_hashes = {k: sha_file(p) for k, p in paths.items()}
        rows = read_jsonl(paths["manifest.jsonl"], "id")
        teacher = read_jsonl(paths["teacher-metadata.jsonl"], "sampleId")
        validate_run_selection(rows)
        if set(rows) != set(teacher) or not rows:
            raise ValueError("Manifest and teacher metadata IDs disagree or empty dataset")
        for sid, row in rows.items():
            if row["validationStatus"] not in ("valid", "suspect"):
                raise ValueError(f"{sid}: invalid curated sample")
            meta = teacher[sid]["metadata"]
            for key in ("repo", "headSha", "jobName", "runAttempt", "conclusion"):
                if key not in meta or meta[key] != row.get(key):
                    raise ValueError(f"{sid}: teacher metadata mismatch on {key}")
        families = read_jsonl(paths["families.jsonl"], "familyId")
        labels = family_labels(rows, families)
        audit = json.loads(paths["curation-audit.json"].read_text(encoding="utf-8"))
        if audit["selection"]["summary"]["families"] != len(families):
            raise ValueError("Family count disagrees with materialization audit")
        pairs = admitted_pairs(rows, read_pairs(paths["pair-scores.jsonl"]), audit)
        records, annotation_hashes, annotation_paths = load_annotations(root, rows, labels)
        protected = set()
        if args.protected_train_ids:
            protected = {
                line.strip()
                for line in args.protected_train_ids.expanduser()
                .read_text(encoding="utf-8")
                .splitlines()
                if line.strip() and not line.lstrip().startswith("#")
            }
        normalized = {}
        for i, (sid, row) in enumerate(sorted(rows.items()), 1):
            path = validate_row(row, root)
            if not positive_int(row.get("lines")) or not positive_int(row.get("bytes")):
                raise ValueError(f"{sid}: invalid line/byte counts")
            normalized[sid] = fingerprint(path, row["sha256"], row["lines"], row["bytes"])
            if i % 25 == 0 or i == len(rows):
                print(f"Fingerprinted {i}/{len(rows)} logs", file=sys.stderr, flush=True)
        groups, edges, relations = build_groups(rows, pairs, normalized)
        membership, assigned, distributions, protected_groups = assign_groups(
            groups, rows, labels, args.train_percent, args.seed, protected
        )
        check_split(rows, membership, groups, edges)
        report = summarize(
            rows,
            labels,
            membership,
            assigned,
            distributions,
            protected_groups,
            protected,
            args.seed,
            args.train_percent,
            groups,
            relations,
        )
        report["sourceHashes"] = source_hashes
        report["annotationHashes"] = annotation_hashes
        report["curationThreshold"] = audit["threshold"]
        report["curationSingleSignalThreshold"] = audit["singleSignalThreshold"]
        temp = Path(tempfile.mkdtemp(prefix=".split-", dir=dataset))
        for p in PARTS:
            ids = sorted(sid for sid in rows if membership[sid] == p)
            write_jsonl(temp / f"{p}_manifest.jsonl", (rows[s] for s in ids))
            write_jsonl(temp / f"{p}_teacher_metadata.jsonl", (teacher[s] for s in ids))
        write_jsonl(
            temp / "split-groups.jsonl",
            (
                dict(groupId=g, split=membership[ids[0]], sampleIds=ids)
                for g, ids in sorted(groups.items())
            ),
        )
        write_jsonl(temp / "split-relations.jsonl", edges)
        report["outputHashes"] = {p.name: sha_file(p) for p in sorted(temp.glob("*.jsonl"))}
        (temp / "split-audit.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        (temp / "split-audit.md").write_text(report_markdown(report), encoding="utf-8")
        if source_hashes != {k: sha_file(p) for k, p in paths.items()} or any(
            sha_file(p) != annotation_hashes[s] for s, p in annotation_paths.items()
        ):
            raise ValueError("Curated input changed during split; refusing publication")
        if output.exists() or output.is_symlink():
            raise ValueError("Frozen split already exists; refusing overwrite")
        temp.rename(output)
        temp = None
        for p, d in report["splits"].items():
            print(
                f"{p.upper()}: {d['samples']} samples ({d['actualPercent']:.2f}%), {d['groups']} groups"
            )
        for warning in report["warnings"]:
            print(f"WARNING: {warning}", file=sys.stderr)
        print(f"Frozen split: {output}")
        return 0
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
        print(f"Split failed: {exc}", file=sys.stderr)
        return 1
    finally:
        if temp is not None:
            shutil.rmtree(temp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
