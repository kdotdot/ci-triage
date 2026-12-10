#!/usr/bin/env python3
"""Offline diagnostic-family analysis and materialization. Python 3.10+, standard library only."""

import argparse
import hashlib
import heapq
import json
import math
import os
import re
import random
import shutil
import sys
import tempfile
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path

CAUSES = ("flaky", "lint", "type", "test", "build", "infra", "unknown")
ACTIONS = ("retry", "local-fix", "escalate", "needs-human")
REVIEW = ("unreviewed", "verified", "corrected", "rejected")
HUMAN = {"verified", "corrected"}
DEFAULT_ALPHA = 0.50
DEFAULT_THRESHOLD = 0.60
DEFAULT_SINGLE_SIGNAL_THRESHOLD = 0.85
DEFAULT_SWEEP = (0.50, 0.55, 0.60, 0.65, 0.70, 0.75, 0.80, 0.90)
DEFAULT_MAX_PER_FAMILY = 2
DEFAULT_SEED = 42
CAPS = (1, 2, 3, 5, 10)
ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
TIMESTAMP = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z\s*")
UUID = re.compile(r"\b[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}\b", re.I)
SHA = re.compile(r"(?<![\w-])[0-9a-f]{40,64}(?![\w-])", re.I)
WORKSPACE = re.compile(r"/home/runner/work/[^/\s]+/[^/\s]+/|/home/runner/work/_temp/", re.I)
# Normalize GitHub request IDs and their associated support timestamp, not arbitrary IDs or dates.
REQUEST_ID = re.compile(
    r"(\b(?:x-github-request-id|request[ _-]id)\s*[:=]?\s*)[0-9a-f]{1,16}(?::[0-9a-f]{1,16}){3,5}(?![\w:])",
    re.I,
)
REQUEST_TIMESTAMP = re.compile(
    r"(<REQUEST_ID>\s+and timestamp\s+)\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:\s+UTC|Z)(?!\w)",
    re.I,
)
END_ACTION = re.compile(r"^##\[end-action(?:\s|\])", re.I)
ACTION_DURATION = re.compile(r"(\bduration_ms\s*=\s*)\d+(?=\s*[;\]])", re.I)
# Preserve source filenames, symbols, versions and error codes; normalize coordinates only.
TOKEN = re.compile(r"[\w]+(?:[./@+-][\w]+)*", re.UNICODE)
STOP = {
    "a",
    "an",
    "the",
    "of",
    "to",
    "in",
    "on",
    "for",
    "with",
    "and",
    "is",
    "was",
    "were",
    "has",
    "have",
    "had",
    "by",
    "from",
    "at",
    "it",
    "as",
    "this",
    "that",
    "be",
    "been",
}
WRAPPER = re.compile(
    r"(?:(?:error:\s*)?process completed with exit code\s*\d+\.?|(?:error:\s*)?command (?:failed|exited) with (?:exit )?(?:code|status)\s*\d+\.?|exit (?:code|status)\s*[:=]?\s*\d+\.?|##\[endgroup\]|(?:error:\s*)?process (?:failed|exited)\.?|(?:error:\s*)?job failed\.?|(?:unknown|unknown cause|insufficient evidence|no diagnostic information|failure|error)\.?|(?:error:\s*)?task failed\.?|(?:error:\s*)?build failed\.?|(?:error:\s*)?tests? failed\.?|exit\s+\d+|##\[group\]\s*run\s+exit\s+\d+)",
    re.I,
)


def read_jsonl(path, key):
    rows = {}
    with path.open(encoding="utf-8") as f:
        for n, line in enumerate(f, 1):
            if not line.strip():
                continue
            row = json.loads(line)
            if (
                not isinstance(row, dict)
                or not isinstance(row.get(key), str)
                or not row[key]
                or row[key] in rows
            ):
                raise ValueError(f"{path}:{n}: missing or duplicate {key}")
            rows[row[key]] = row
    return rows


def read_annotations(directory, files=None):
    if not directory.is_dir():
        raise ValueError(f"Missing annotations directory: {directory}")
    records = {}
    for path in sorted(directory.glob("*.json")):
        raw = path.read_bytes()
        obj = json.loads(raw.decode("utf-8"))
        if (
            not isinstance(obj, dict)
            or not isinstance(obj.get("sampleId"), str)
            or not obj["sampleId"]
            or obj["sampleId"] in records
        ):
            raise ValueError(f"Invalid or duplicate annotation: {path}")
        records[obj["sampleId"]] = obj
        if files is not None:
            files[obj["sampleId"]] = (path.name, raw)
    return records


def validate(record, n):
    if record.get("schemaVersion") != "1.0" or record.get("reviewStatus") not in REVIEW:
        raise ValueError("Invalid annotation schema or reviewStatus")
    label = record["annotation"]
    if not isinstance(label, dict) or set(label) != {
        "cause",
        "action",
        "rootCause",
        "evidenceLines",
    }:
        raise ValueError("Invalid annotation fields")
    cause, action, root, ids = (label[k] for k in ("cause", "action", "rootCause", "evidenceLines"))
    if cause not in CAUSES or action not in ACTIONS:
        raise ValueError("Invalid cause/action")
    if (action == "retry" and cause not in ("flaky", "infra")) or (
        action == "local-fix" and cause != "lint"
    ):
        raise ValueError("Invalid cause/action combination")
    if root is not None and (not isinstance(root, str) or not root.strip() or len(root) > 500):
        raise ValueError("Invalid rootCause")
    if (
        not isinstance(ids, list)
        or len(ids) > 20
        or any(type(i) is not int or not 1 <= i <= n for i in ids)
        or ids != sorted(set(ids))
    ):
        raise ValueError("Invalid evidenceLines")
    return label


def resolve_raw_path(root, row):
    raw_root = (root / "raw_gh_logs").resolve()
    repo = row["repo"]
    if (
        not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo)
        or any(p in (".", "..", "audit", "annotations") for p in repo.split("/")[:1])
        or repo.split("/")[1] in (".", "..")
    ):
        raise ValueError("Invalid repository")
    rel = Path(row["rawPath"])
    repo_root = (raw_root / repo).resolve()
    path = (root / rel).resolve()
    if (
        rel.is_absolute()
        or not repo_root.is_relative_to(raw_root)
        or not path.is_relative_to(repo_root)
        or any(path.is_relative_to(raw_root / x) for x in ("audit", "annotations"))
    ):
        raise ValueError("rawPath outside raw repository logs")
    return path


def extract_evidence(root, row, ids):
    path = resolve_raw_path(root, row)
    sha = hashlib.sha256()
    wanted, result = set(ids), []
    n = 0
    with path.open("rb") as f:
        for n, line in enumerate(f, 1):
            sha.update(line)
            if n in wanted:
                text = line[:-1].removesuffix(b"\r") if line.endswith(b"\n") else line
                result.append((n, text.decode("utf-8")))
    if sha.hexdigest() != row["sha256"] or n != row["lines"] or len(result) != len(ids):
        raise ValueError("Log hash/line count differs from manifest; rerun audit")
    return result


def normalize(text):
    text = TIMESTAMP.sub("", ANSI.sub("", text)).strip()
    text = re.sub(r"^##\[(?:error|warning|notice)\]\s*", "", text, flags=re.I)
    if not text or WRAPPER.fullmatch(text):
        return ""
    text = REQUEST_ID.sub(r"\1<REQUEST_ID>", text)
    text = REQUEST_TIMESTAMP.sub(r"\1<REQUEST_TIMESTAMP>", text)
    if END_ACTION.match(text):
        text = ACTION_DURATION.sub(r"\1<ACTION_DURATION_MS>", text)
    text = UUID.sub("<UUID>", text)
    text = SHA.sub("<SHA>", text)
    text = WORKSPACE.sub("<WORKSPACE>/", text)
    # Only coordinates attached to recognizable source paths, not arbitrary numbers.
    text = re.sub(
        r"([\w./\\-]+\.[A-Za-z][A-Za-z0-9]*)(:\d+(?::\d+)?|\(\d+,\s*\d+\))(?=[:\s,)]|$)",
        r"\1:<LOC>",
        text,
    )
    return " ".join(text.casefold().split())


def tokens(text):
    return frozenset(
        t
        for t in TOKEN.findall(text)
        if t not in STOP
        and t
        not in {
            "uuid",
            "sha",
            "workspace",
            "loc",
            "request_id",
            "request_timestamp",
            "action_duration_ms",
        }
    )


def jaccard(a, b):
    return len(a & b) / len(a | b) if a and b else 0.0


def prepare(root, audit, annotations, include_suspect=False, snapshot=None):
    rows = read_jsonl(audit / "manifest.jsonl", "id")
    teacher = read_jsonl(audit / "teacher-metadata.jsonl", "sampleId")
    if rows.keys() != teacher.keys():
        raise ValueError("Manifest and teacher metadata IDs disagree")
    files = {} if snapshot is not None else None
    records = read_annotations(annotations, files)
    if snapshot is not None:
        snapshot.update(rows=rows, teacher=teacher, records=records, annotation_files=files)
    samples, excluded, seen = {}, [], set()
    allowed = {"valid", "suspect"} if include_suspect else {"valid"}
    for sid, row in sorted(rows.items()):
        key = (row["repo"].lower(), row["runId"])
        if type(key[1]) is not int or key[1] < 1 or key in seen:
            raise ValueError("Manifest must contain one job-log per repo/run")
        seen.add(key)
        meta = teacher[sid]["metadata"]
        if not isinstance(meta, dict) or any(
            k not in meta or meta[k] != row[k]
            for k in ("repo", "headSha", "jobName", "runAttempt", "conclusion")
        ):
            raise ValueError(f"Metadata mismatch: {sid}")
        record = records.get(sid)
        if row["validationStatus"] not in ("valid", "suspect", "invalid"):
            raise ValueError(f"Unknown validationStatus: {sid}")
        reason = None
        if row["validationStatus"] not in allowed:
            reason = "validation_" + row["validationStatus"]
        elif record is None:
            reason = "missing_annotation"
        elif record.get("reviewStatus") == "rejected":
            reason = "rejected"
        if reason:
            excluded.append({"sampleId": sid, "reason": reason})
            continue
        try:
            n = row["lines"]
            if type(n) is not int or n < 1:
                raise ValueError("Invalid line count")
            label = validate(record, n)
            evidence = extract_evidence(root, row, label["evidenceLines"])
        except (OSError, ValueError, KeyError, TypeError) as e:
            raise ValueError(f"{sid}: {e}") from e
        normalized_root = normalize(label["rootCause"] or "")
        normalized_evidence = [(i, normalize(t)) for i, t in evidence]
        et = frozenset().union(*(tokens(t) for _, t in normalized_evidence))
        rt = tokens(normalized_root)
        samples[sid] = dict(
            sampleId=sid,
            repo=row["repo"],
            cause=label["cause"],
            action=label["action"],
            reviewStatus=record["reviewStatus"],
            validationStatus=row["validationStatus"],
            rootCause=label["rootCause"],
            evidenceLines=label["evidenceLines"],
            rootTokens=rt,
            evidenceTokens=et,
            normalizedRoot=normalized_root,
            evidencePreview=[
                {
                    "line": i,
                    "text": t[:1000],
                    "normalized": clean[:1000],
                    "truncated": max(len(t), len(clean)) > 1000,
                    "informative": bool(tokens(clean)),
                }
                for (i, t), (_, clean) in zip(evidence, normalized_evidence)
            ],
        )
        if len(samples) % 25 == 0:
            print(f"Validated {len(samples)} annotated logs", file=sys.stderr, flush=True)
    excluded.extend(
        {"sampleId": sid, "reason": "annotation_outside_manifest"}
        for sid in sorted(records.keys() - rows.keys())
    )
    return samples, excluded, {"manifestRows": len(rows), "annotationRecords": len(records)}


def common_signals(x, y):
    """Only a signal available in BOTH samples can support a comparison."""
    return (
        bool(x["rootTokens"] and y["rootTokens"]),
        bool(x["evidenceTokens"] and y["evidenceTokens"]),
    )


def signal_mode(x, y):
    return {
        (True, True): "both",
        (True, False): "root-only",
        (False, True): "evidence-only",
        (False, False): "none",
    }[common_signals(x, y)]


def pair_scores(samples, alpha, minimum, single_threshold=DEFAULT_SINGLE_SIGNAL_THRESHOLD):
    """Store only eligible edges. Single-signal scores must pass both thresholds.

    Filtering single-signal edges once at the fixed floor preserves the exact
    complete-linkage hierarchy for every general threshold in the sweep.
    """
    buckets = defaultdict(list)
    for sid, s in sorted(samples.items()):
        buckets[(s["repo"].lower(), s["cause"])].append(sid)
    result, count = {}, 0
    for ids in buckets.values():
        for a, b in combinations(ids, 2):
            count += 1
            x, y = samples[a], samples[b]
            r = jaccard(x["rootTokens"], y["rootTokens"])
            e = jaccard(x["evidenceTokens"], y["evidenceTokens"])
            root_available, evidence_available = common_signals(x, y)
            if root_available and evidence_available:
                score = alpha * r + (1 - alpha) * e
                required = minimum
            elif root_available or evidence_available:
                score = r if root_available else e
                required = max(minimum, single_threshold)
            else:
                continue
            if score >= required:
                result[(a, b)] = (score, r, e)
    return result, count


def complete_linkage(ids, scores, minimum):
    """Sparse exact complete linkage. Heap ties break by lexicographic cluster IDs.

    Edges below the lowest threshold can never support a subsequent merge.
    """
    neighbors = {sid: {} for sid in ids}
    heap = []
    for (a, b), (score, _, _) in scores.items():
        neighbors[a][b] = neighbors[b][a] = score
        heap.append((-score, a, b))
    heapq.heapify(heap)
    members = {sid: (sid,) for sid in ids}
    merges = []
    while heap:
        neg, a, b = heapq.heappop(heap)
        score = -neg
        if a not in members or b not in members or neighbors[a].get(b) != score:
            continue
        if score < minimum:
            break
        left, right = members[a], members[b]
        common = set(neighbors[a]) & set(neighbors[b])
        links = {c: min(neighbors[a][c], neighbors[b][c]) for c in common}
        for c in list(neighbors[a]):
            neighbors[c].pop(a, None)
        for c in list(neighbors[b]):
            neighbors[c].pop(b, None)
        del neighbors[b], members[b]
        neighbors[a] = {}
        members[a] = tuple(sorted(left + right))
        merges.append((score, a, b))
        for c, s in sorted(links.items()):
            if s >= minimum:
                neighbors[a][c] = neighbors[c][a] = s
                u, v = sorted((a, c))
                heapq.heappush(heap, (-s, u, v))
    return merges


def partition(ids, merges, threshold):
    groups = {sid: [sid] for sid in ids}
    for score, a, b in merges:
        if score < threshold:
            break
        groups[a].extend(groups.pop(b))
    return sorted((sorted(g) for g in groups.values()), key=lambda g: (-len(g), g[0]))


def counts(samples, ids, key):
    return dict(sorted(Counter(samples[sid][key] for sid in ids).items()))


def stats(samples, groups):
    n = sum(map(len, groups))
    sizes = Counter(map(len, groups))
    return dict(
        samples=n,
        families=len(groups),
        singletonFamilies=sizes[1],
        multiSampleFamilies=len(groups) - sizes[1],
        samplesInMultiSampleFamilies=n - sizes[1],
        excessOverOnePerFamily=n - len(groups),
        largestFamily=max(sizes, default=0),
        sizeHistogram={str(k): v for k, v in sorted(sizes.items())},
        mixedActionFamilies=sum(len(counts(samples, g, "action")) > 1 for g in groups),
        humanReviewed=sum(samples[s]["reviewStatus"] in HUMAN for g in groups for s in g),
        missingRootSignal=sum(not samples[s]["rootTokens"] for g in groups for s in g),
        missingEvidenceSignal=sum(not samples[s]["evidenceTokens"] for g in groups for s in g),
    )


def cap_simulation(samples, groups, cap):
    # Cardinalities only: no representative selection. Human maximum assumes one
    # representative per action where possible (when actions > cap, report conflict).
    retained = sum(min(cap, len(g)) for g in groups)
    by_cause, by_repo = Counter(), Counter()
    human_max, action_conflicts = 0, 0
    for g in groups:
        k = min(cap, len(g))
        by_cause[samples[g[0]]["cause"]] += k
        by_repo[samples[g[0]]["repo"]] += k
        by_action = defaultdict(list)
        for sid in g:
            by_action[samples[sid]["action"]].append(samples[sid]["reviewStatus"] in HUMAN)
        h = sum(sum(v) for v in by_action.values())
        if len(by_action) > k:
            action_conflicts += 1
            # With more actions than slots, every selected sample must have a
            # different action to maximize coverage. Count reviewed actions.
            human_max += min(k, sum(any(v) for v in by_action.values()))
        else:
            mandatory_nonhuman = sum(not any(v) for v in by_action.values())
            human_max += min(h, k - mandatory_nonhuman)
    return dict(
        cap=cap,
        possibleSamples=retained,
        removed=len(samples) - retained,
        byCause=dict(sorted(by_cause.items())),
        byRepository=dict(sorted(by_repo.items())),
        maxHumanReviewed=human_max,
        actionCoverageConflicts=action_conflicts,
        meets300=retained >= 300,
        canMeet100Human=human_max >= 100,
        meets5Repositories=len(by_repo) >= 5,
    )


def family_rows(samples, groups, scores):
    result = []
    for group in groups:
        a = samples[group[0]]
        pair_values = [scores[(x, y)][0] for x, y in combinations(group, 2)]
        # Full SHA of sorted IDs is stable for unchanged membership.
        fid = hashlib.sha256(
            json.dumps(group, ensure_ascii=False, separators=(",", ":")).encode()
        ).hexdigest()
        members = [
            {k: v for k, v in samples[s].items() if k not in ("rootTokens", "evidenceTokens")}
            for s in group
        ]
        result.append(
            dict(
                familyId=fid,
                repo=a["repo"],
                cause=a["cause"],
                size=len(group),
                sampleIds=group,
                actions=counts(samples, group, "action"),
                reviewStatuses=counts(samples, group, "reviewStatus"),
                minSimilarity=min(pair_values) if pair_values else None,
                meanSimilarity=sum(pair_values) / len(pair_values) if pair_values else None,
                pairSignalModes=dict(
                    sorted(
                        Counter(
                            signal_mode(samples[x], samples[y]) for x, y in combinations(group, 2)
                        ).items()
                    )
                ),
                members=members,
            )
        )
    return result


def analyze(
    samples,
    excluded,
    source,
    alpha,
    threshold,
    sweep,
    single_threshold=DEFAULT_SINGLE_SIGNAL_THRESHOLD,
    max_per_family=DEFAULT_MAX_PER_FAMILY,
    seed=DEFAULT_SEED,
):
    if type(max_per_family) is not int or max_per_family < 1:
        raise ValueError("max_per_family must be a positive integer")
    caps = sorted(set(CAPS) | {max_per_family})
    thresholds = sorted(set(sweep) | {threshold})
    minimum = min(thresholds)
    scores, compared = pair_scores(samples, alpha, minimum, single_threshold)
    merges = complete_linkage(sorted(samples), scores, minimum)
    sensitivity = []
    for t in thresholds:
        groups = partition(sorted(samples), merges, t)
        sensitivity.append(
            dict(
                threshold=t,
                **stats(samples, groups),
                capSimulation=[cap_simulation(samples, groups, c) for c in caps],
            )
        )
    groups = partition(sorted(samples), merges, threshold)
    families = family_rows(samples, groups, scores)
    by_repo, by_cause = defaultdict(list), defaultdict(list)
    for group in groups:
        s = samples[group[0]]
        by_repo[s["repo"]].append(group)
        by_cause[s["cause"]].append(group)
    report = dict(
        schemaVersion=3,
        mode="analyze-only",
        source=source,
        alpha=alpha,
        threshold=threshold,
        singleSignalThreshold=single_threshold,
        normalizerVersion=3,
        maxPerFamily=max_per_family,
        selectionSeed=seed,
        scope="same repository (case-insensitive) and cause",
        similarity="weighted Jaccard on common normalized token sets; single-signal fallback",
        clustering="complete-linkage",
        comparedPairs=compared,
        storedPairs=len(scores),
        minimumStoredSimilarity=minimum,
        excludedByReason=dict(sorted(Counter(e["reason"] for e in excluded).items())),
        summary=stats(samples, groups),
        byCause={k: stats(samples, v) for k, v in sorted(by_cause.items())},
        byRepository={k: stats(samples, v) for k, v in sorted(by_repo.items())},
        byAction=counts(samples, samples, "action"),
        byReviewStatus=counts(samples, samples, "reviewStatus"),
        byCauseAction=[
            {"cause": c, "action": a, "count": n}
            for (c, a), n in sorted(
                Counter((s["cause"], s["action"]) for s in samples.values()).items()
            )
        ],
        capSimulation=[cap_simulation(samples, groups, c) for c in caps],
        thresholdSensitivity=sensitivity,
        largestFamilies=[
            {k: f[k] for k in ("familyId", "repo", "cause", "size", "actions", "minSimilarity")}
            | {"exampleRootCause": f["members"][0]["rootCause"]}
            for f in families[:30]
        ],
        limitations=[
            "Lexical similarity is a hypothesis, not a verified diagnostic equivalence.",
            "If only one signal is available in both samples, its Jaccard score is used and must pass max(general threshold, single-signal threshold). No shared signal means no edge.",
            "GitHub request IDs, associated support timestamps and end-action duration_ms values are normalized. Generic wrappers, including standalone exit N and ##[group]Run exit N, are ignored by a limited regex list.",
            "Same repo/cause only; cross-repository duplicates and conflicting cause labels are not detected.",
            "Complete linkage prevents chaining within families but high-score pairs can still cross family boundaries.",
            "The configured selection seed is recorded only; analysis is deterministic without random selection.",
            "Cap simulation is not selection. Human count is the maximum under maximal action coverage. No ecosystem inference.",
            "Current annotations do not bind their original log hash; verification checks current raw bytes against the current manifest.",
            "No class quotas, no split, no copying or editing logs or annotations.",
        ],
    )
    report["configuredCapSimulation"] = next(
        c for c in report["capSimulation"] if c["cap"] == max_per_family
    )
    family_ids = {sid: f["familyId"] for f in families for sid in f["sampleIds"]}
    pairs = [
        dict(
            sampleIdA=a,
            sampleIdB=b,
            similarity=s,
            rootSimilarity=r,
            evidenceSimilarity=e,
            signalMode=signal_mode(samples[a], samples[b]),
            requiredThreshold=threshold
            if signal_mode(samples[a], samples[b]) == "both"
            else max(threshold, single_threshold),
            familyIdA=family_ids[a],
            familyIdB=family_ids[b],
            sameFamily=family_ids[a] == family_ids[b],
        )
        for (a, b), (s, r, e) in sorted(scores.items(), key=lambda p: (-p[1][0], p[0]))
    ]
    above = [p for p in pairs if p["similarity"] >= p["requiredThreshold"]]
    report["aboveThresholdCrossFamilyPairs"] = sum(not p["sameFamily"] for p in above)
    report["aboveThresholdPairsBySignalMode"] = dict(
        sorted(Counter(p["signalMode"] for p in above).items())
    )
    report["aboveThresholdCrossFamilyPairsBySignalMode"] = dict(
        sorted(Counter(p["signalMode"] for p in above if not p["sameFamily"]).items())
    )
    report["familiesUsingSingleSignal"] = sum(
        any(f["pairSignalModes"].get(k, 0) for k in ("root-only", "evidence-only"))
        for f in families
    )
    return report, families, pairs


def cell(x):
    return str(x).replace("|", r"\|").replace("\n", " ").replace("\r", " ")


def markdown(r):
    s = r["summary"]
    out = [
        "# Análisis de familias diagnósticas",
        "",
        f"Muestras analizadas: **{s['samples']}** · Familias: **{s['families']}** · Verificadas/corregidas: **{s['humanReviewed']}**.",
        f"Umbral exploratorio: {r['threshold']:.2f}; mínimo con una sola señal: {r['singleSignalThreshold']:.2f}; peso rootCause: {r['alpha']:.2f}; pares comparados: {r['comparedPairs']}.",
        "",
        f"Límite propuesto: {r['maxPerFamily']}; semilla de selección futura: {r['selectionSeed']} (no interviene en el análisis).",
        "",
        "No se ha seleccionado ni copiado ninguna muestra. Los grupos son hipótesis léxicas, no etiquetas nuevas.",
        "",
        "## Tamaños de familia",
        "",
        "| Tamaño | Familias | Muestras |",
        "|---:|---:|---:|",
    ]
    out += [f"| {k} | {v} | {int(k) * v} |" for k, v in s["sizeHistogram"].items()]
    for title, key in [("Por causa", "byCause"), ("Por repositorio", "byRepository")]:
        out += [
            "",
            f"## {title}",
            "",
            "| Grupo | Muestras | Familias | Singleton | Mayor familia | Verificadas/corregidas |",
            "|---|---:|---:|---:|---:|---:|",
        ]
        out += [
            f"| {cell(k)} | {v['samples']} | {v['families']} | {v['singletonFamilies']} | {v['largestFamily']} | {v['humanReviewed']} |"
            for k, v in r[key].items()
        ]
    out += [
        "",
        "## Sensibilidad al umbral",
        "",
        "| Umbral | Familias | Singleton | Mayor familia | Cap 1 | Cap 2 | Cap 3 | Cap 5 |",
        "|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for t in r["thresholdSensitivity"]:
        caps = {c["cap"]: c["possibleSamples"] for c in t["capSimulation"]}
        out.append(
            f"| {t['threshold']:.2f} | {t['families']} | {t['singletonFamilies']} | {t['largestFamily']} | {caps[1]} | {caps[2]} | {caps[3]} | {caps[5]} |"
        )
    out += [
        "",
        "## Simulación de límites (sin seleccionar)",
        "",
        "| Máximo por familia | Muestras posibles | Retiradas | Máx. verificadas/corregidas | Familias con conflicto de acciones | ≥300 | ≥100 humanas posibles |",
        "|---:|---:|---:|---:|---:|---|---|",
    ]
    for c in r["capSimulation"]:
        out.append(
            f"| {c['cap']} | {c['possibleSamples']} | {c['removed']} | {c['maxHumanReviewed']} | {c['actionCoverageConflicts']} | {'Sí' if c['meets300'] else 'No'} | {'Sí' if c['canMeet100Human'] else 'No'} |"
        )
    c = r["configuredCapSimulation"]
    out += [
        "",
        f"Con el límite configurado ({c['cap']}): {c['possibleSamples']} muestras posibles; máximo {c['maxHumanReviewed']} revisadas por humanos; {c['actionCoverageConflicts']} conflictos de cobertura de acciones.",
    ]
    if not (c["meets300"] and c["canMeet100Human"] and c["meets5Repositories"]):
        out.append(
            "**ADVERTENCIA:** el límite configurado puede incumplir los requisitos mínimos; no se ha relajado el límite."
        )
    out += [
        "",
        "## Familias más grandes (hasta 30)",
        "",
        "| Familia (prefijo) | Repo | Causa | N | Sim. mínima | Ejemplo rootCause |",
        "|---|---|---|---:|---:|---|",
    ]
    for f in r["largestFamilies"]:
        m = f["minSimilarity"]
        m = "—" if m is None else f"{m:.3f}"
        out.append(
            f"| {f['familyId'][:12]} | {cell(f['repo'])} | {f['cause']} | {f['size']} | {m} | {cell(f['exampleRootCause'])} |"
        )
    out += [
        "",
        "## Cobertura y exclusiones",
        "",
        f"Sin señal rootCause: {s['missingRootSignal']}; sin señal de evidencia: {s['missingEvidenceSignal']}; familias con acciones diferentes: {s['mixedActionFamilies']}; pares por encima del umbral en familias distintas: {r['aboveThresholdCrossFamilyPairs']}.",
        "",
        "| Motivo | N |",
        "|---|---:|",
    ]
    out += [f"| {k} | {v} |" for k, v in r["excludedByReason"].items()] or ["| Ninguno | 0 |"]
    out += [
        "",
        "## Comparaciones por señal disponible",
        "",
        f"Familias con al menos un par comparado usando una sola señal: {r['familiesUsingSingleSignal']}.",
        "",
        "| Señal compartida | Pares admitidos al umbral actual | De ellos, en familias distintas |",
        "|---|---:|---:|",
    ]
    for key in ("both", "root-only", "evidence-only"):
        out.append(
            f"| {key} | {r['aboveThresholdPairsBySignalMode'].get(key, 0)} | {r['aboveThresholdCrossFamilyPairsBySignalMode'].get(key, 0)} |"
        )
    if r["mode"] == "materialized":
        out[0] = "# Curación y materialización del dataset"
        out[5] = (
            f"Límite aplicado: {r['maxPerFamily']}; semilla de selección: {r['selectionSeed']}."
        )
        out[7] = (
            "Las estadísticas anteriores al apartado de selección describen el conjunto elegible antes de curar."
        )
        sel = r["selection"]
        ss = sel["summary"]
        out += [
            "",
            "## Selección materializada",
            "",
            f"**{ss['samples']}** muestras; **{ss['families']}** familias; **{ss['humanReviewed']}** revisadas por humanos; **{sel['removedByCap']}** retiradas por límite.",
            f"Bytes de logs: {sel['logBytes']}; pares conservados: {sel['storedPairs']}; pares similares entre familias distintas: {sel['aboveThresholdCrossFamilyPairs']}.",
            f"Conflictos de cobertura de acciones: {sel['actionCoverageConflicts']}.",
        ]
        for title, key in [
            ("Causa", "byCause"),
            ("Acción", "byAction"),
            ("Repositorio", "byRepository"),
            ("Estado de revisión", "byReviewStatus"),
            ("Motivo de exclusión", "excludedByReason"),
        ]:
            out += ["", f"### {title}", "", "| Grupo | N |", "|---|---:|"]
            out += [f"| {cell(k)} | {v} |" for k, v in sel[key].items()]
        out += ["", "### Requisitos", "", "| Requisito | Cumple |", "|---|---|"]
        for label, key in [
            ("≥300 muestras", "meets300"),
            ("≥100 revisadas", "meets100Human"),
            ("≥5 repositorios", "meets5Repositories"),
        ]:
            out.append(f"| {label} | {'Sí' if sel[key] else 'No'} |")
        out += [""] + ["**ADVERTENCIA:** " + w for w in sel["warnings"]]
    out += ["", "## Limitaciones", ""] + ["- " + v for v in r["limitations"]]
    return "\n".join(out) + "\n"


def atomic_write(path, text):
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".curation-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def select_samples(samples, families, cap=DEFAULT_MAX_PER_FAMILY, seed=DEFAULT_SEED):
    """Maximize (action coverage, reviewed count) in each family, then seeded ties.

    If the cap cannot cover every action, choose different actions, prioritizing
    those with reviewed members. Otherwise reserve one per action, then fill
    the remaining slots with reviewed members first. No global class quotas.
    """
    if type(cap) is not int or cap < 1:
        raise ValueError("cap must be a positive integer")
    rng = random.Random(seed)
    selected = {}
    seen = set()
    for f in sorted(families, key=lambda x: x["familyId"]):
        ids = sorted(f["sampleIds"])
        if not ids or len(ids) != len(set(ids)) or seen.intersection(ids):
            raise ValueError("Invalid family partition")
        seen.update(ids)
        rng.shuffle(ids)
        ids.sort(key=lambda sid: samples[sid]["reviewStatus"] not in HUMAN)
        by_action = {}
        for sid in ids:
            by_action.setdefault(samples[sid]["action"], sid)
        k = min(cap, len(ids))
        chosen = list(by_action.values())[:k]
        if len(chosen) < k:
            chosen_set = set(chosen)
            chosen.extend([sid for sid in ids if sid not in chosen_set][: k - len(chosen)])
        selected[f["familyId"]] = sorted(chosen)
    if seen != set(samples) or len(selected) != len(families):
        raise ValueError("Families must partition all eligible samples")
    return selected


def jsonl(rows):
    return "".join(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n" for row in rows)


def write_reports(output, report, families, pairs, excluded):
    atomic_write(output / "families.jsonl", jsonl(families))
    atomic_write(output / "pair-scores.jsonl", jsonl(pairs))
    atomic_write(output / "excluded.jsonl", jsonl(excluded))
    atomic_write(
        output / "curation-audit.json",
        json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
    )
    atomic_write(output / "curation-audit.md", markdown(report))


def check_destination(output):
    # Never overwrite an existing dataset (including an eventual split), or
    # follow a symlink. No history or backup is created by this script.
    if output.is_symlink() or output.exists():
        raise ValueError(
            f"Destination already exists: {output}. Remove or move it explicitly before regenerating."
        )
    if output.resolve() != output:
        raise ValueError("Destination must not traverse symlinks")


def verify_copy(path, row):
    sha = hashlib.sha256()
    lines, size, last = 0, 0, b""
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            sha.update(chunk)
            lines += chunk.count(b"\n")
            size += len(chunk)
            last = chunk[-1:]
    lines += int(size > 0 and last != b"\n")
    if sha.hexdigest() != row["sha256"] or lines != row["lines"]:
        raise ValueError(f"Copied log differs from manifest: {row['id']}")
    return size


def selection_result(samples, families, pairs, excluded, report):
    chosen = select_samples(samples, families, report["maxPerFamily"], report["selectionSeed"])
    ids = {sid for group in chosen.values() for sid in group}
    groups = list(chosen.values())
    # Recompute family statistics for the retained members. Keep source IDs
    # so the graph edges and manifest still use the same identifiers.
    scores = {
        (p["sampleIdA"], p["sampleIdB"]): (
            p["similarity"],
            p["rootSimilarity"],
            p["evidenceSimilarity"],
        )
        for p in pairs
        if p["sampleIdA"] in ids and p["sampleIdB"] in ids
    }
    retained_families = []
    removed = []
    for f in families:
        fid = f["familyId"]
        group = chosen[fid]
        retained = family_rows(samples, [group], scores)[0]
        retained.update(familyId=fid, sourceSize=f["size"])
        retained_families.append(retained)
        removed.extend(
            dict(sampleId=sid, reason="family_cap", familyId=fid)
            for sid in f["sampleIds"]
            if sid not in ids
        )
    retained_pairs = [p for p in pairs if p["sampleIdA"] in ids and p["sampleIdB"] in ids]
    above = [p for p in retained_pairs if p["similarity"] >= p["requiredThreshold"]]
    conflicts = sum(
        set(counts(samples, chosen[f["familyId"]], "action")) != set(f["actions"]) for f in families
    )
    summary = stats(samples, groups)
    result = dict(
        summary=summary,
        removedByCap=len(removed),
        byCause=counts(samples, ids, "cause"),
        byRepository=counts(samples, ids, "repo"),
        byAction=counts(samples, ids, "action"),
        byReviewStatus=counts(samples, ids, "reviewStatus"),
        byCauseAction=[
            dict(cause=c, action=a, count=n)
            for (c, a), n in sorted(
                Counter((samples[s]["cause"], samples[s]["action"]) for s in ids).items()
            )
        ],
        actionCoverageConflicts=conflicts,
        storedPairs=len(retained_pairs),
        aboveThresholdCrossFamilyPairs=sum(not p["sameFamily"] for p in above),
        meets300=len(ids) >= 300,
        meets100Human=summary["humanReviewed"] >= 100,
        meets5Repositories=len(counts(samples, ids, "repo")) >= 5,
    )
    expected = report["configuredCapSimulation"]
    if (
        len(ids) != expected["possibleSamples"]
        or summary["humanReviewed"] != expected["maxHumanReviewed"]
        or result["byCause"] != expected["byCause"]
        or result["byRepository"] != expected["byRepository"]
        or conflicts != expected["actionCoverageConflicts"]
    ):
        raise ValueError("Selection does not match the cap simulation")
    warnings = []
    for key, message in [
        ("meets300", "Fewer than 300 selected samples."),
        ("meets100Human", "Fewer than 100 human-reviewed selected samples."),
        ("meets5Repositories", "Fewer than 5 selected repositories."),
    ]:
        if not result[key]:
            warnings.append(message)
    if conflicts:
        warnings.append(f"{conflicts} families cannot retain all actions under the configured cap.")
    result["warnings"] = warnings
    return ids, retained_families, retained_pairs, excluded + removed, result


def materialize(root, output, samples, families, pairs, excluded, report, snapshot):
    check_destination(output)
    ids, retained_families, retained_pairs, all_excluded, result = selection_result(
        samples, families, pairs, excluded, report
    )
    family_ids = {sid: f["familyId"] for f in retained_families for sid in f["sampleIds"]}
    report = dict(
        report,
        schemaVersion=4,
        mode="materialized",
        selection=result,
        rawPathBase="DATASETS_DIR",
        annotationPathBase="DATASETS_DIR",
        selectionPolicy="per family: maximize action coverage, then human-reviewed count, seeded tie-breaking; strict cap",
    )
    report["limitations"] = [
        v
        for v in report["limitations"]
        if not v.startswith(("The configured selection seed", "No class quotas"))
    ] + [
        "Source analysis statistics describe all eligible samples; selection statistics describe the materialized subset.",
        "No class quotas, no split; copies preserve original log bytes and current annotation records.",
        "Only retained endpoints are present in pair-scores.jsonl; threshold pairs do not guarantee independence across families or repositories.",
        "Metadata contains retrospective fields for audit/labeling, not necessarily available during inference.",
        "Ecosystem coverage is not inferred automatically. Samples used for component tuning must be protected during the split.",
    ]
    # Stage on the same filesystem; a failed copy never exposes a partial dataset.
    with tempfile.TemporaryDirectory(dir=root, prefix=".curation-stage-") as tmp:
        stage = Path(tmp) / output.name
        (stage / "logs").mkdir(parents=True)
        (stage / "annotations").mkdir()
        manifests, teachers = [], []
        total_bytes = 0
        for i, sid in enumerate(sorted(ids), 1):
            row = dict(snapshot["rows"][sid])
            path = resolve_raw_path(root, row)
            relative_log = Path("logs") / path.relative_to((root / "raw_gh_logs").resolve())
            target = stage / relative_log
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists():
                raise ValueError(f"Duplicate destination log: {sid}")
            shutil.copyfile(path, target)
            total_bytes += verify_copy(target, row)
            name, annotation_bytes = snapshot["annotation_files"][sid]
            relative_annotation = Path("annotations") / name
            with (stage / relative_annotation).open("xb") as f:
                f.write(annotation_bytes)
            row.update(
                rawPath=(output.relative_to(root) / relative_log).as_posix(),
                annotationPath=(output.relative_to(root) / relative_annotation).as_posix(),
                familyId=family_ids[sid],
            )
            manifests.append(row)
            teachers.append(snapshot["teacher"][sid])
            if i % 25 == 0:
                print(f"Copied and verified {i}/{len(ids)} logs", file=sys.stderr, flush=True)
        result["logBytes"] = total_bytes
        result["excludedByReason"] = dict(
            sorted(Counter(x["reason"] for x in all_excluded).items())
        )
        atomic_write(stage / "manifest.jsonl", jsonl(manifests))
        atomic_write(stage / "teacher-metadata.jsonl", jsonl(teachers))
        write_reports(stage, report, retained_families, retained_pairs, all_excluded)
        check_destination(output)
        stage.rename(output)
    return result


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--analyze-only", action="store_true", help="Analyze without selecting or copying samples"
    )
    mode.add_argument(
        "--materialize",
        action="store_true",
        help="Select and copy the dataset to DATASETS_DIR/failed_gh_ci",
    )
    p.add_argument("--datasets-dir", type=Path, default=os.environ.get("DATASETS_DIR"))
    p.add_argument("--audit-dir", type=Path)
    p.add_argument("--annotations-dir", type=Path)
    p.add_argument("--include-suspect", action="store_true")
    p.add_argument(
        "--alpha", type=float, default=DEFAULT_ALPHA, help="Weight of rootCause (default .5)"
    )
    p.add_argument(
        "--threshold",
        type=float,
        default=DEFAULT_THRESHOLD,
        help="Exploratory family threshold (default .60)",
    )
    p.add_argument(
        "--single-signal-threshold",
        type=float,
        default=DEFAULT_SINGLE_SIGNAL_THRESHOLD,
        help="Minimum Jaccard for pairs with only one common signal (default .85; general threshold also applies)",
    )
    p.add_argument(
        "--max-per-family",
        type=int,
        default=DEFAULT_MAX_PER_FAMILY,
        help="Strict maximum per family (default 2)",
    )
    p.add_argument(
        "--seed",
        type=int,
        default=DEFAULT_SEED,
        help="Selection seed (default 42; analysis remains deterministic)",
    )
    p.add_argument(
        "--thresholds",
        type=float,
        nargs="+",
        default=DEFAULT_SWEEP,
        help="Threshold sensitivity grid",
    )
    args = p.parse_args(argv)
    if args.max_per_family < 1:
        p.error("max-per-family must be a positive integer")
    if args.datasets_dir is None:
        p.error("Set DATASETS_DIR or --datasets-dir")
    if not math.isfinite(args.alpha) or not 0 <= args.alpha <= 1:
        p.error("alpha must be in [0,1]")
    if any(
        not math.isfinite(t) or not 0 < t <= 1
        for t in [args.threshold, args.single_signal_threshold, *args.thresholds]
    ):
        p.error("thresholds must be in (0,1]")
    root = args.datasets_dir.expanduser().resolve()
    audit = (args.audit_dir or root / "raw_gh_logs/audit").expanduser().resolve()
    annotations = (args.annotations_dir or root / "raw_gh_logs/annotations").expanduser().resolve()
    output = root / "raw_gh_logs/audit/curation-analysis"
    try:
        if output.resolve() != output or output.parent.resolve() != output.parent:
            raise ValueError("Analysis output must not be a symlink")
        destination = root / "failed_gh_ci"
        if args.materialize:
            check_destination(destination)
        snapshot = {} if args.materialize else None
        samples, excluded, source = prepare(
            root, audit, annotations, args.include_suspect, snapshot
        )
        if not samples:
            raise ValueError("No eligible annotated samples; no report produced")
        print(f"Comparing {len(samples)} eligible samples...", file=sys.stderr, flush=True)
        report, families, pairs = analyze(
            samples,
            excluded,
            source,
            args.alpha,
            args.threshold,
            args.thresholds,
            args.single_signal_threshold,
            args.max_per_family,
            args.seed,
        )
        if args.materialize:
            result = materialize(
                root, destination, samples, families, pairs, excluded, report, snapshot
            )
            print(
                f"Selected: {result['summary']['samples']} | families: {result['summary']['families']} | human-reviewed: {result['summary']['humanReviewed']} | dataset: {destination}"
            )
            for warning in result["warnings"]:
                print(f"WARNING: {warning} Cap unchanged.", file=sys.stderr)
            return 0
        output.mkdir(parents=True, exist_ok=True)
        write_reports(output, report, families, pairs, excluded)
        print(f"Samples: {len(samples)} | families: {len(families)} | reports: {output}")
        c = report["configuredCapSimulation"]
        print(
            f"Proposed cap {c['cap']}: {c['possibleSamples']} samples | at most {c['maxHumanReviewed']} human-reviewed | {c['actionCoverageConflicts']} action coverage conflicts"
        )
        if not (c["meets300"] and c["canMeet100Human"] and c["meets5Repositories"]):
            print(
                "WARNING: proposed cap may not meet 300 samples, 100 human-reviewed labels or 5 repositories; cap unchanged.",
                file=sys.stderr,
            )
        if c["actionCoverageConflicts"]:
            print(
                "WARNING: proposed cap cannot preserve all actions in some families.",
                file=sys.stderr,
            )
        return 0
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print(f"Curation failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
