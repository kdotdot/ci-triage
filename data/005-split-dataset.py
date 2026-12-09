#!/usr/bin/env python3
"""Deterministic, group-disjoint train/eval split of audited CI logs.

Input: at most one selected job-log per (repo, runId), produced by 002.
Only fixed, label-free identities and exact raw/normalized hashes are used to split.
Do not use the fingerprinting rules as diagnostic preprocessing rules.
Standard library only. Outputs are frozen in a new directory (no overwrite).
"""

import argparse
import hashlib
import json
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
PARTS = ('train', 'eval')
TIMESTAMP = re.compile(rb'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z[ \t]?')
ANSI = re.compile(rb'\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)')
SHA = re.compile(r'[0-9a-fA-F]{40}')
DIGEST = re.compile(r'[0-9a-fA-F]{64}')


def compact(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def read_jsonl(path, key):
    rows = {}
    with path.open(encoding='utf-8') as f:
        for number, line in enumerate(f, 1):
            if not line.strip():
                continue
            row = json.loads(line)
            if not isinstance(row, dict) or not isinstance(row.get(key), str) or not row[key]:
                raise ValueError(f'{path}:{number}: invalid {key}')
            if row[key] in rows:
                raise ValueError(f'{path}:{number}: duplicate {key}: {row[key]}')
            rows[row[key]] = row
    return rows


def validate_run_selection(rows):
    """The upstream 002 auditor is the only place where a job is selected."""
    seen = {}
    for sid, row in rows.items():
        repo, run_id = row.get('repo'), row.get('runId')
        if not isinstance(repo, str) or not repo.strip() or type(run_id) is not int or run_id <= 0:
            raise ValueError(f'{sid}: missing/invalid repo or runId; rerun 002')
        for field in ('runAttempt', 'jobId'):
            if type(row.get(field)) is not int or row[field] <= 0:
                raise ValueError(f'{sid}: missing/invalid {field}; rerun 002')
        key = (repo.lower(), run_id)
        if key in seen:
            raise ValueError(f'Multiple job-logs for {repo} run {run_id}: {seen[key]} and {sid}; '
                             'rerun 002-audit-raw-dataset.py (one job-log per run)')
        seen[key] = sid
    return len(seen)


def write_jsonl(path, rows):
    with path.open('w', encoding='utf-8') as f:
        for row in rows:
            f.write(compact(row) + '\n')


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
    sid = row['id']
    repo = row.get('repo')
    if not isinstance(repo, str) or not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', repo) or any(p in ('.', '..') for p in repo.split('/')):
        raise ValueError(f'{sid}: invalid repo')
    for key in ('runId', 'runAttempt', 'jobId'):
        if not positive_int(row.get(key)):
            raise ValueError(f'{sid}: missing/invalid {key}')
    if not isinstance(row.get('headSha'), str) or not SHA.fullmatch(row['headSha']):
        raise ValueError(f'{sid}: missing/invalid full headSha; fix audit before splitting')
    if not isinstance(row.get('sha256'), str) or not DIGEST.fullmatch(row['sha256']):
        raise ValueError(f'{sid}: missing/invalid raw SHA-256')
    if not isinstance(row.get('rawPath'), str):
        raise ValueError(f'{sid}: missing rawPath')
    raw_path = Path(row['rawPath'])
    if raw_path.is_absolute():
        raise ValueError(f'{sid}: rawPath must be relative to DATASETS_DIR')
    path = (root / raw_path).resolve()
    repo_root = (root / 'raw_gh_logs' / repo).resolve()
    if not path.is_relative_to(repo_root) or not path.is_file():
        raise ValueError(f'{sid}: missing log or path outside repository: {path}')
    if any(str(issue).startswith('mismatch_') for issue in row.get('validationIssues', [])):
        raise ValueError(f'{sid}: contradictory identities; repair or exclude in audit')
    return path


def fingerprint(path, expected_sha):
    """Verify raw SHA-256 and calculate exact normalized SHA-256.

    Fixed normalization for leakage detection only; no approximate similarity.
    Memory O(max line length).
    """
    raw_sha = hashlib.sha256()
    normal_sha = hashlib.sha256()
    count = 0
    with path.open('rb') as f:
        for raw in f:
            raw_sha.update(raw)
            line = TIMESTAMP.sub(b'', ANSI.sub(b'', raw)).strip()
            if not line:
                continue
            normal_sha.update(line + b'\n')
            count += 1
    if raw_sha.hexdigest() != expected_sha.lower():
        raise ValueError(f'{path}: SHA-256 mismatch; rerun 002')
    if not count:
        raise ValueError(f'{path}: no nonblank normalized content')
    return normal_sha.hexdigest()


def pull_request_keys(root, row, cache):
    """Use explicit associations only; GitHub can omit PRs (e.g. forks)."""
    repo, run_id = row['repo'].lower(), row['runId']
    key = (repo, run_id)
    if key in cache:
        return cache[key]
    path = root / 'raw_gh_logs' / row['repo'] / 'runs' / str(run_id) / 'run.json'
    try:
        run = json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        cache[key] = ([], 'missing_run')
        return cache[key]
    if not isinstance(run, dict) or run.get('id') != run_id:
        raise ValueError(f'{path}: invalid run identity')
    if run.get('head_sha') and str(run['head_sha']).lower() != row['headSha'].lower():
        raise ValueError(f'{path}: inconsistent head SHA')
    prs = run.get('pull_requests')
    if not isinstance(prs, list):
        cache[key] = ([], 'unknown')
        return cache[key]
    keys = set()
    for pr in prs:
        if not isinstance(pr, dict):
            continue
        if positive_int(pr.get('id')):
            keys.add(('pr_id', pr['id']))
        base = pr.get('base') or {}
        base_repo = (base.get('repo') or {}) if isinstance(base, dict) else {}
        base_name = base_repo.get('full_name') if isinstance(base_repo, dict) else None
        if positive_int(pr.get('number')):
            keys.add(('pr_number', str(base_name or repo).lower(), pr['number']))
    cache[key] = (sorted(keys), 'associated' if keys else 'no_association')
    return cache[key]


def build_groups(rows, root, progress=True):
    uf = UnionFind(rows)
    owners, relations, pr_cache = {}, Counter(), {}
    pr_status = Counter()
    edges = []

    def link(a, b, reason, **extra):
        relations[reason] += 1
        uf.union(a, b)
        edges.append(dict(a=a, b=b, reason=reason, **extra))

    def register(sid, key):
        if key in owners:
            link(sid, owners[key], key[0])
        else:
            owners[key] = sid

    # Fingerprint and verify every original file, including exact copies.
    for i, (sid, row) in enumerate(sorted(rows.items()), 1):
        path = validate_row(row, root)
        repo = row['repo'].lower()
        for key in [('job', repo, row['jobId']), ('run', repo, row['runId']),
                    ('commit', row['headSha'].lower()), ('raw_sha', row['sha256'].lower())]:
            register(sid, key)
        if row.get('relatedGroupId'):
            register(sid, ('related_group', str(row['relatedGroupId']).lower()))
        if row.get('exactDuplicateGroupId'):
            register(sid, ('duplicate_group', str(row['exactDuplicateGroupId']).lower()))
        prs, status = pull_request_keys(root, row, pr_cache)
        pr_status[status] += 1
        for key in prs:
            register(sid, key)
        register(sid, ('normalized_sha', fingerprint(path, row['sha256'])))
        if progress and (i % 25 == 0 or i == len(rows)):
            print(f'Fingerprinted {i}/{len(rows)} logs', file=sys.stderr, flush=True)

    groups = defaultdict(list)
    for sid in sorted(rows):
        groups[uf.find(sid)].append(sid)
    return dict(groups), edges, dict(relations), dict(pr_status)


def assign_groups(groups, rows, train_percent, seed):
    """Largest groups first; minimize normalized per-repo target deviations.

    Use train_percent of eligible samples per repository as a soft target,
    rounded to the nearest integer (half up); assign the remainder to eval.
    Ensure both splits are globally nonempty if at least two groups exist.
    """
    if not 0 < train_percent < 100:
        raise ValueError('train_percent must be strictly between 0 and 100')
    if len(groups) < 2:
        raise ValueError('Fewer than two independent components; cannot make train/eval without leakage')
    totals = Counter(row['repo'] for row in rows.values())
    targets = {}
    for repo, total in sorted(totals.items()):
        train = int(total * train_percent / 100 + 0.5)
        targets[repo] = dict(train=train, eval=total - train)
    hist = {g: Counter(rows[sid]['repo'] for sid in members) for g, members in groups.items()}
    rng = random.Random(seed)
    order = sorted(groups)
    rng.shuffle(order)
    order.sort(key=lambda g: -len(groups[g]))
    counts = {p: Counter() for p in PARTS}
    assigned = {p: [] for p in PARTS}

    def error(repo, part, n):
        # Equal repository weighting; targets of zero are allowed for tiny repos.
        target = targets[repo][part]
        return ((n - target) / max(1, totals[repo])) ** 2

    def delta(g, p, sign=1):
        return sum(error(r, p, counts[p][r] + sign*n) - error(r, p, counts[p][r]) for r, n in hist[g].items())

    for i, g in enumerate(order):
        empty = [p for p in PARTS if not assigned[p]]
        choices = empty if len(order) - i == len(empty) else PARTS
        part = min(choices, key=lambda p: (delta(g, p), PARTS.index(p)))
        counts[part].update(hist[g])
        assigned[part].append(g)

    # Small deterministic local improvement; never split a group or empty a partition.
    for _ in range(10):
        changed = False
        for p in PARTS:
            for g in sorted(assigned[p]):
                if len(assigned[p]) == 1:
                    break
                q = min((x for x in PARTS if x != p), key=lambda x: delta(g, x))
                if delta(g, p, -1) + delta(g, q) < -1e-12:
                    assigned[p].remove(g)
                    assigned[q].append(g)
                    counts[p].subtract(hist[g])
                    counts[q].update(hist[g])
                    changed = True
        if not changed:
            break
    membership = {sid: p for p in PARTS for g in assigned[p] for sid in groups[g]}
    if set(membership) != set(rows) or not all(assigned.values()):
        raise RuntimeError('Invalid split assignment')
    return membership, targets, counts, assigned


def check_split(rows, membership, groups, edges):
    if set(rows) != set(membership):
        raise RuntimeError('Missing or extra sample IDs')
    for members in groups.values():
        if len({membership[sid] for sid in members}) != 1:
            raise RuntimeError('Connected component crosses splits')
    for e in edges:
        if membership[e['a']] != membership[e['b']]:
            raise RuntimeError(f"Leakage on {e['reason']}")
    for name, key in [('job', lambda r: (r['repo'].lower(), r['jobId'])),
                      ('run', lambda r: (r['repo'].lower(), r['runId'])),
                      ('commit', lambda r: r['headSha'].lower()),
                      ('raw SHA', lambda r: r['sha256'].lower())]:
        seen = {}
        for sid, row in rows.items():
            k, p = key(row), membership[sid]
            if k in seen and seen[k] != p:
                raise RuntimeError(f'{name} crosses splits')
            seen[k] = p


def report_markdown(report):
    out = ['# Auditoría del split', '',
           f"Muestras elegibles: **{report['eligible']}** · Componentes independientes detectados: **{report['groups']}**.",
           f"Manifiesto de origen: {report['sourceSamples']} muestras / {report['sourceRuns']} runs únicos.",
           'Un único job-log por (repo, runId); no se vuelve a seleccionar ningún representante en el split.',
           f"Objetivo por repositorio (muestras elegibles): TRAIN {report['trainPercentTarget']:g} % / EVAL {report['evalPercentTarget']:g} %.",
           'Los objetivos se redondean al entero más próximo (empates hacia arriba). Los grupos son indivisibles, por lo que las proporciones reales pueden diferir.',
           '', '| Repositorio | Train (objetivo) | Eval (objetivo) | Train real (%) | Eval real (%) |', '|---|---:|---:|---:|---:|']
    for repo, d in report['byRepository'].items():
        out.append('| ' + repo + ' | ' + ' | '.join(f"{d[p]} ({d['target'][p]})" for p in PARTS)
                   + ' | ' + ' | '.join(f"{d['actualPercent'][p]:.2f}" for p in PARTS) + ' |')
    out += ['', '| Split | Muestras | Componentes | % real |', '|---|---:|---:|---:|']
    for p, d in report['splits'].items():
        out.append(f"| {p} | {d['samples']} | {d['groups']} | {d['actualPercent']:.2f} |")
    out += ['', '## Controles de leakage', '',
            '- Sin cruces de IDs, jobs, runs, commits, SHA-256 raw, grupos normalizados ni relaciones detectadas.',
            '- Agrupación transitiva; igualdad de hashes exactos global entre repositorios.',
            '- Sin comparación de similitud textual aproximada. El hash normalizado elimina timestamps iniciales, ANSI, espacios en los extremos y líneas vacías.',
            '- Logs casi idénticos o fallos causalmente equivalentes pueden quedar en splits distintos si no comparten ninguna relación conservada.',
            '', '| Tipo de relación | Enlaces detectados |', '|---|---:|']
    out += [f'| {k} | {v} |' for k, v in sorted(report['relations'].items())]
    out += ['', '### Cobertura de asociaciones PR', '', '| Estado | Muestras |', '|---|---:|']
    out += [f'| {k} | {v} |' for k, v in sorted(report['prCoverage'].items())]
    out += ['', '## Incidencias y limitaciones', '',
            f"Exclusiones por estado: `{compact(report['excludedByStatus'])}`.",
            f"Mayor componente: {report['largestGroup']} muestras.",
            '- PR no asociado no significa PR inexistente. No se agrupa por rama, workflow o repositorio completo.',
            '- Split dentro de los mismos repositorios; no mide generalización a repositorios nuevos.',
            '- No estratifica por causa: las etiquetas no intervienen en el split.',
            '- Conserva posibles duplicados entre runs distintos dentro del mismo split; un log por run no garantiza independencia causal.',
            '- No usar eval para diseñar patrones, prompt, hiperparámetros ni selección del modelo.',
            '- Para seleccionar configuraciones, usar solo TRAIN (por ejemplo, validación cruzada por grupos). EVAL queda reservado para la evaluación final.',
            '- Manifiestos congelados: no regenerar el split tras observar resultados.', '']
    out += ['## Advertencias', ''] + ([f'- {w}' for w in report['warnings']] or ['- Ninguna advertencia de cobertura.'])
    return '\n'.join(out) + '\n'


def sha_file(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--datasets-dir', type=Path, default=os.environ.get('DATASETS_DIR'))
    parser.add_argument('--manifest', type=Path, help='Default: $DATASETS_DIR/raw_gh_logs/audit/manifest.jsonl')
    parser.add_argument('--teacher-metadata', type=Path, help='Default: teacher-metadata.jsonl beside input manifest')
    parser.add_argument('--output-dir', type=Path, help='Default: audit/splits (must not exist)')
    parser.add_argument('--train-percent', type=float, default=TRAIN_PERCENT,
                        help='Target percentage of eligible samples per repository in TRAIN (default: 75); remainder EVAL')
    parser.add_argument('--seed', type=int, default=SEED)
    parser.add_argument('--include-suspect', action='store_true', help='Include suspect rows only if identities and raw hash are verifiable')
    args = parser.parse_args(argv)
    if not args.datasets_dir:
        parser.error('DATASETS_DIR/--datasets-dir is required')
    if not 0 < args.train_percent < 100:
        parser.error('--train-percent must be strictly between 0 and 100')
    root = Path(args.datasets_dir).expanduser().resolve()
    audit = root / 'raw_gh_logs' / 'audit'
    manifest_path = (args.manifest or audit / 'manifest.jsonl').expanduser().resolve()
    teacher_path = (args.teacher_metadata or manifest_path.with_name('teacher-metadata.jsonl')).expanduser().resolve()
    output = (args.output_dir or audit / 'splits').expanduser().resolve()
    if not output.is_relative_to(audit.resolve()) or output == audit.resolve():
        parser.error('Output must be a new subdirectory of raw_gh_logs/audit/')
    temp = None
    try:
        if output.exists():
            raise ValueError(f'Frozen split already exists: {output}; refusing overwrite')
        source_hashes = dict(manifest=sha_file(manifest_path), teacherMetadata=sha_file(teacher_path))
        all_rows = read_jsonl(manifest_path, 'id')
        teacher = read_jsonl(teacher_path, 'sampleId')
        source_runs = validate_run_selection(all_rows)
        if set(all_rows) != set(teacher):
            raise ValueError('Manifest and teacher metadata IDs disagree; rerun 002')
        if not all(isinstance(rec.get('metadata'), dict) for rec in teacher.values()):
            raise ValueError('Invalid teacher metadata record')
        for sid, rec in teacher.items():
            for field in ('repo', 'headSha', 'jobName', 'runAttempt'):
                if field in rec['metadata'] and rec['metadata'][field] != all_rows[sid].get(field):
                    raise ValueError(f'{sid}: teacher metadata disagrees with manifest on {field}')
        if any(row.get('validationStatus') not in ('valid', 'suspect', 'invalid') for row in all_rows.values()):
            raise ValueError('Unknown validationStatus')
        eligible_status = {'valid', 'suspect'} if args.include_suspect else {'valid'}
        rows = {sid: row for sid, row in all_rows.items() if row['validationStatus'] in eligible_status}
        excluded = Counter(row['validationStatus'] for sid, row in all_rows.items() if sid not in rows)
        groups, edges, relations, pr_status = build_groups(rows, root)
        membership, targets, counts, assigned = assign_groups(groups, rows, args.train_percent, args.seed)
        check_split(rows, membership, groups, edges)
        validate_run_selection(rows)
        if source_hashes != dict(manifest=sha_file(manifest_path), teacherMetadata=sha_file(teacher_path)):
            raise ValueError('Input manifests changed during split; retry with frozen input')
        warnings = []
        by_repo = {}
        for repo, target in targets.items():
            d = {p: counts[p][repo] for p in PARTS}
            total = sum(d.values())
            by_repo[repo] = dict(d, target=target,
                                 actualPercent={p: round(100 * d[p] / total, 2) for p in PARTS})
            missing = [p for p in PARTS if d[p] == 0]
            if missing:
                warnings.append(f'{repo}: no samples in {", ".join(missing)}; groups not broken to force coverage.')
        if any(pr_status.get(k, 0) for k in ('missing_run', 'unknown', 'no_association')):
            warnings.append('PR associations are incomplete; commits/runs and content checks still apply.')
        report = dict(schemaVersion=4, seed=args.seed, trainPercentTarget=args.train_percent,
                      evalPercentTarget=100 - args.train_percent,
                      samplePolicy='one_job_per_repository_run', sourceSamples=len(all_rows),
                      sourceRuns=source_runs, eligibleRuns=len(rows),
                      sourceHashes=source_hashes, sourceManifest=str(manifest_path), sourceTeacherMetadata=str(teacher_path),
                      eligible=len(rows), excludedByStatus=dict(excluded), includeSuspect=args.include_suspect,
                      groups=len(groups), largestGroup=max(map(len, groups.values())),
                      relations=relations, prCoverage=pr_status,
                      fingerprint=dict(algorithm="sha256", raw=True, normalized=True, approximateSimilarity=False),
                      splits={p: dict(samples=sum(v == p for v in membership.values()), groups=len(assigned[p]),
                                      actualPercent=round(100 * sum(v == p for v in membership.values()) / len(rows), 2)) for p in PARTS},
                      byRepository=by_repo, warnings=warnings, leakageChecksPassed=True)
        output.parent.mkdir(parents=True, exist_ok=True)
        temp = Path(tempfile.mkdtemp(prefix='.split-', dir=output.parent))
        for part in PARTS:
            ids = sorted(sid for sid, p in membership.items() if p == part)
            write_jsonl(temp / f'{part}_manifest.jsonl', (rows[sid] for sid in ids))
            write_jsonl(temp / f'{part}_teacher_metadata.jsonl', (teacher[sid] for sid in ids))
        write_jsonl(temp / 'split-groups.jsonl', (dict(groupId=g, split=membership[members[0]], sampleIds=members) for g, members in sorted(groups.items())))
        write_jsonl(temp / 'split-relations.jsonl', edges)
        report['outputHashes'] = {p.name: sha_file(p) for p in sorted(temp.glob('*.jsonl'))}
        (temp / 'split-audit.json').write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True)+'\n', encoding='utf-8')
        (temp / 'split-audit.md').write_text(report_markdown(report), encoding='utf-8')
        if output.exists():
            raise ValueError('Output appeared during split; refusing overwrite')
        temp.rename(output)
        temp = None
        for repo, d in by_repo.items():
            print(repo + ': ' + ' | '.join(f'{p}={d[p]}' for p in PARTS))
        print(f'Groups: {len(groups)} | ' + ' | '.join(f"{p}={report['splits'][p]['samples']}" for p in PARTS))
        for warning in warnings:
            print(f'WARNING: {warning}', file=sys.stderr)
        print(f'Frozen split: {output}')
        return 0
    except (OSError, ValueError, RuntimeError) as exc:
        print(f'Split failed: {exc}', file=sys.stderr)
        return 1
    finally:
        if temp is not None:
            shutil.rmtree(temp, ignore_errors=True)


if __name__ == '__main__':
    sys.exit(main())
