#!/usr/bin/env python3
"""Offline Qwen3 token audit of one selected job-log per repository/run.
No model weights, generation, GPU or log reduction. Run 002 first.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

DATA = Path(__file__).resolve().parent
CONTEXTS = (4096, 8192, 12288, 16384, 24576, 32768, 40960, 65536, 131072)
RETRY_REMINDER = '\nReturn only a valid JSON object matching the exact output contract.'
METRICS = {
    'rawLogTokens': 'Log original decodificado en UTF-8, sin numeración.',
    'numberedLogTokens': 'Log con índices físicos originales, como en 003.',
    'metadataTokens': 'JSON compacto de los metadatos efectivos, incluido el escenario y logCoverage.',
    'baseInputTokens': 'Entrada completa con log vacío: prompt, metadatos, JSON y plantilla chat.',
    'inputTokens': 'Entrada completa con log numerado, sin recordatorio de reintento.',
    'retryInputTokens': 'Entrada completa con el recordatorio de formato del segundo intento.',
    'requiredInputTokens': 'Máximo entre inputTokens y retryInputTokens; presupuesto de entrada del 003.',
    'requiredContextTokens': 'requiredInputTokens más la reserva de generación configurada.',
}


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False)


def payload_json(value):
    # Same serialization as 003: escape untrusted control-token spellings.
    return compact(value).replace('<|', r'\u003c|').replace('<think>', r'\u003cthink>').replace('</think>', r'\u003c/think>')


def sha(data):
    return hashlib.sha256(data).hexdigest()


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f'Duplicate JSON key: {key}')
        result[key] = value
    return result


def read_jsonl(path, key):
    records = {}
    with path.open(encoding='utf-8') as file:
        for number, line in enumerate(file, 1):
            if not line.strip():
                continue
            row = json.loads(line, object_pairs_hook=unique_object)
            if not isinstance(row, dict) or not isinstance(row.get(key), str) or not row[key]:
                raise ValueError(f'Invalid {key} in {path}:{number}')
            if row[key] in records:
                raise ValueError(f'Duplicate {key} in {path}:{number}')
            records[row[key]] = row
    return records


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


def physical_lines(raw):
    # Match the current 003: split only on LF and remove CR only from CRLF.
    parts = raw.split(b'\n')
    ends_in_lf = raw.endswith(b'\n')
    if parts and parts[-1] == b'':
        parts.pop()
    return [(part.removesuffix(b'\r') if i < len(parts) - 1 or ends_in_lf else part).decode('utf-8')
            for i, part in enumerate(parts)]


def read_raw(row, root):
    raw_root = (root / 'raw_gh_logs').resolve()
    path = (root / row['rawPath']).resolve()
    if not path.is_relative_to(raw_root) or any(path.is_relative_to(raw_root / n) for n in ('audit', 'annotations')):
        raise ValueError('rawPath must point to an original repository log')
    raw = path.read_bytes()
    if sha(raw) != row.get('sha256'):
        raise ValueError('SHA-256 differs from manifest; rerun 002')
    lines = physical_lines(raw)
    if len(lines) != row.get('lines'):
        raise ValueError('Physical line count differs from manifest; rerun 002')
    return raw, lines


def count(tokenizer, text):
    # Counting long sequences is intentional. Never truncate and never feed a model.
    return len(tokenizer.encode(text, add_special_tokens=False, truncation=False, verbose=False))


def chat_count(tokenizer, prompt, payload, thinking, retry=False):
    messages = [
        {'role': 'system', 'content': prompt + (RETRY_REMINDER if retry else '')},
        {'role': 'user', 'content': payload_json(payload)},
    ]
    rendered = tokenizer.apply_chat_template(messages, tokenize=False,
                                             add_generation_prompt=True,
                                             enable_thinking=thinking)
    return count(tokenizer, rendered)


def measure(row, metadata, root, tokenizer, prompt, args, capabilities):
    result = dict(sampleId=row['id'], repo=row.get('repo'), rawPath=row.get('rawPath'),
                  runId=row['runId'], runAttempt=row['runAttempt'], jobId=row['jobId'],
                  validationStatus=row.get('validationStatus'), lines=row.get('lines'),
                  logSha256=row.get('sha256'), promptTokens=args.prompt_tokens,
                  status='unmeasurable', error=None)
    result.update(dict.fromkeys(METRICS))
    try:
        raw, lines = read_raw(row, root)
        result['rawLogTokens'] = count(tokenizer, raw.decode('utf-8'))
        numbered = '\n'.join(f'{i} | {line}' for i, line in enumerate(lines, 1))
        result['numberedLogTokens'] = count(tokenizer, numbered)
        if not lines:
            raise ValueError('Empty log: 003 cannot label this sample')
        if not isinstance(metadata, dict):
            raise ValueError('Missing teacher metadata object')
        if {'previousAttempts', 'localFixCapabilities', 'logCoverage'} & metadata.keys():
            raise ValueError('Unexpected scenario fields in teacher-metadata.jsonl')
        # Do not silently measure stale/mismatched diagnostic records.
        for key in ('repo', 'headSha', 'jobName', 'runAttempt', 'conclusion'):
            if key not in metadata or key not in row or metadata[key] != row[key]:
                raise ValueError(f'Metadata mismatch: {key}; rerun 002')
        meta = dict(metadata)
        meta['previousAttempts'] = [] if args.first_triage else None
        meta['localFixCapabilities'] = capabilities.get(row['id'], [])
        meta['logCoverage'] = {'originalLineCount': len(lines), 'mode': 'full', 'visibleLineCount': len(lines)}
        result['metadataTokens'] = count(tokenizer, payload_json(meta))
        result['baseInputTokens'] = chat_count(tokenizer, prompt, {'log': '', 'metadata': meta}, args.thinking)
        payload = {'log': numbered, 'metadata': meta}
        result['inputTokens'] = chat_count(tokenizer, prompt, payload, args.thinking)
        result['retryInputTokens'] = chat_count(tokenizer, prompt, payload, args.thinking, retry=True)
        result['requiredInputTokens'] = max(result['inputTokens'], result['retryInputTokens'])
        result['requiredContextTokens'] = result['requiredInputTokens'] + args.max_new_tokens
        result['status'] = 'measured'
    except (OSError, ValueError, KeyError, TypeError) as exc:
        result['error'] = f'{type(exc).__name__}: {exc}'
    return result


def distribution(values):
    values = sorted(v for v in values if v is not None)
    if not values:
        return dict(count=0, min=None, mean=None, p50=None, p75=None, p90=None, p95=None, p99=None, max=None)
    return dict(count=len(values), min=values[0], mean=round(statistics.mean(values), 2),
                p50=statistics.median(values),
                **{f'p{p}': values[math.ceil(p / 100 * len(values)) - 1] for p in (75, 90, 95, 99)}, max=values[-1])


def coverage(rows, contexts, reserve):
    measured = [r for r in rows if r['status'] == 'measured']
    result = []
    for context in contexts:
        fits = sum(r['requiredContextTokens'] <= context for r in measured)
        result.append(dict(contextTokens=context, inputBudget=context-reserve,
                           fits=fits, exceeds=len(measured)-fits, unmeasurable=len(rows)-len(measured),
                           measured=len(measured), total=len(rows),
                           percentMeasured=round(100*fits/len(measured), 2) if measured else None,
                           percentAll=round(100*fits/len(rows), 2) if rows else None))
    return result


def summarize(rows, args):
    return dict(total=len(rows), measured=sum(r['status'] == 'measured' for r in rows),
                unmeasurable=sum(r['status'] != 'measured' for r in rows),
                distributions={k: distribution(r[k] for r in rows) for k in METRICS},
                coverage=coverage(rows, args.contexts, args.max_new_tokens))


def report_for(rows, args, provenance):
    groups = defaultdict(list)
    statuses = defaultdict(list)
    for row in rows:
        groups[row['repo'] or '(unknown)'].append(row)
        statuses[row['validationStatus'] or '(unknown)'].append(row)
    largest = sorted((r for r in rows if r['status'] == 'measured'),
                     key=lambda r: (-r['requiredContextTokens'], r['sampleId']))[:15]
    return dict(schemaVersion=2, configuration=provenance, summary=summarize(rows, args),
                byRepository={k: summarize(v, args) for k, v in sorted(groups.items())},
                byValidationStatus={k: summarize(v, args) for k, v in sorted(statuses.items())},
                largestSamples=largest,
                errors=dict(Counter(r['error'] for r in rows if r['error'])))


def markdown(report):
    cfg, s = report['configuration'], report['summary']
    def fmt(v):
        return '—' if v is None else str(v)
    out = ['# Auditoría del presupuesto de tokens (Qwen3)', '',
           f"Muestras: **{s['total']}** · Medidas completas: **{s['measured']}** · No medibles: **{s['unmeasurable']}**.", '',
           'Cada muestra corresponde a un único job-log seleccionado por (repo, runId) en 002.', '',
           '## Configuración', '',
           f"- Runs únicos: {cfg['uniqueRuns']}; política: `{cfg['samplePolicy']}`.",
           f"- SHA-256 del manifiesto: `{cfg['sourceHashes']['manifest']}`.",
           f"- SHA-256 de teacher metadata: `{cfg['sourceHashes']['teacherMetadata']}`.",
           f"- Tokenizador: `{cfg['tokenizerPath']}` (Transformers {cfg['transformersVersion']}).",
           f"- Prompt: `{cfg['promptPath']}`; **{cfg['promptTokens']} tokens** aislado.",
           f"- Thinking: `{cfg['thinking']}`; primer triage simulado: `{cfg['firstTriage']}`.",
           f"- Reserva de generación: **{cfg['maxNewTokens']} tokens**.",
           f"- Longitud declarada por el tokenizador: {cfg['tokenizerModelMaxLength']} (no es garantía de contexto utilizable).",
           '- Sin RTK, normalización, extractos ni inferencia. Los logs se numeran únicamente en memoria como en 003.', '',
           '## Distribución de tokens', '',
           '| Métrica | N | Min | Media | P50 | P75 | P90 | P95 | P99 | Max |',
           '|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|']
    for k, d in s['distributions'].items():
        out.append('| `'+k+'` | '+' | '.join(fmt(d[x]) for x in ('count','min','mean','p50','p75','p90','p95','p99','max'))+' |')
    out += ['', '## Cobertura por contexto total', '',
            'Una muestra cabe si `requiredContextTokens <= contextTokens`. Se incluyen prompt, metadata, plantilla, recordatorio de formato y reserva de generación.', '',
            '| Contexto | Entrada disponible | Caben | Exceden | No medibles | % medibles | % todas |',
            '|---:|---:|---:|---:|---:|---:|---:|']
    for c in s['coverage']:
        out.append('| '+' | '.join(fmt(c[x]) for x in ('contextTokens','inputBudget','fits','exceeds','unmeasurable','percentMeasured','percentAll'))+' |')
    out += ['', '## Cobertura por estado de validación', '',
            'El recuento incluye todos los representantes presentes en el nuevo manifiesto (incluidos suspect y legacy si fueron seleccionados). Los jobs excluidos por 002 no se miden. Medible no equivale a elegible para etiquetado.', '',
            '| Estado | Contexto | Total | Medibles | Caben | % todas |', '|---|---:|---:|---:|---:|---:|']
    for k, g in report['byValidationStatus'].items():
        for c in g['coverage']:
            out.append(f"| {k} | {c['contextTokens']} | {g['total']} | {g['measured']} | {c['fits']} | {fmt(c['percentAll'])} |")
    out += ['', '## Distribución por repositorio', '',
            '| Repositorio | Total | Medibles | P50 entrada | P95 entrada | Max entrada | P95 contexto requerido |',
            '|---|---:|---:|---:|---:|---:|---:|']
    for k, g in report['byRepository'].items():
        d = g['distributions']['requiredInputTokens']
        out.append(f"| {k} | {g['total']} | {g['measured']} | {fmt(d['p50'])} | {fmt(d['p95'])} | {fmt(d['max'])} | {fmt(g['distributions']['requiredContextTokens']['p95'])} |")
    out += ['', '### Cobertura por repositorio (%)', '',
            '| Repositorio | '+' | '.join(str(c) for c in cfg['contexts'])+' |',
            '|---|'+'---:|'*len(cfg['contexts'])]
    for k, g in report['byRepository'].items():
        out.append('| '+k+' | '+' | '.join(fmt(c['percentAll']) for c in g['coverage'])+' |')
    out += ['', '## 15 muestras con mayor contexto requerido', '',
            '| Sample ID | Log numerado | Metadata | Entrada | Contexto requerido |', '|---|---:|---:|---:|---:|']
    for r in report['largestSamples']:
        out.append(f"| `{r['sampleId']}` | {r['numberedLogTokens']} | {r['metadataTokens']} | {r['requiredInputTokens']} | {r['requiredContextTokens']} |")
    out += ['', '## Incidencias', '', 'Los errores completos y los conteos individuales están en `token-manifest.jsonl`.']
    if report['errors']:
        out += ['', '| Tipo de error | Muestras |', '|---|---:|']
        types = Counter()
        for error, n in report['errors'].items():
            types[error.split(':', 1)[0]] += n
        out.extend(f'| {k} | {v} |' for k,v in sorted(types.items()))
    else:
        out += ['', 'Ninguna.']
    out += ['', '## Diccionario de campos', '', '| Campo | Significado |', '|---|---|',
            '| `sampleId`, `repo`, `rawPath` | Identidad, repositorio y ruta del log original. |',
            '| `runId`, `runAttempt`, `jobId` | Identidad del run y del job-log representante, sin modificar los IDs de 002. |',
            '| `validationStatus`, `lines`, `logSha256` | Estado, líneas físicas y hash procedentes del manifiesto. |',
            '| `promptTokens` | Tokens del prompt aislado; constante para toda la auditoría. |',
            '| `status`, `error` | Medición completa o no medible, con motivo si falla. |']
    out += [f'| `{k}` | {v} |' for k,v in METRICS.items()]
    out += ['', '## Interpretación y límites', '',
            '- Los componentes aislados no se suman para calcular la entrada: el JSON, los escapes y las fronteras de tokenización pueden cambiar los conteos. La entrada completa se tokeniza directamente.',
            '- P50 es la mediana; P75/P90/P95/P99 usan rango más cercano. Las distribuciones excluyen valores null y pueden tener distintos N.',
            '- La columna % todas incluye las muestras no medibles en el denominador, mientras que % medibles las excluye. No se asigna un conteo cero a un archivo ausente.',
            '- Los contextos superiores a 32768 son escenarios teóricos: el 003 inspeccionado limita el contexto a 32768. La capacidad del modelo, configuración posicional y VRAM se verifican aparte.',
            '- Los tokens de generación son una reserva, no una predicción de la longitud real de la respuesta.',
            '- Esta auditoría mide la plantilla HF del checkpoint seleccionado; no demuestra equivalencia exacta con otros tokenizadores o GGUF.',
            '- Los conteos de tokens no miden memoria GPU, calidad diagnóstica, latencia ni permiten garantizar que una muestra quepa en VRAM.', '']
    return '\n'.join(out)


def atomic_write(path, text):
    tmp = path.with_suffix(path.suffix + '.part')
    try:
        tmp.write_text(text, encoding='utf-8')
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def arguments(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--datasets-dir', type=Path, default=os.environ.get('DATASETS_DIR'))
    p.add_argument('--tokenizer', type=Path, help='Local checkpoint directory; default $MODELS_DIR/Qwen/Qwen3-8B')
    p.add_argument('--prompt', type=Path, default=DATA/'prompts/AI_GEN_LABELING_PROMPT_v1.md')
    p.add_argument('--thinking', action='store_true')
    p.add_argument('--first-triage', action='store_true')
    p.add_argument('--local-fix-capabilities', type=Path)
    p.add_argument('--max-new-tokens', type=int, help='Default 4096 with thinking, otherwise 768')
    p.add_argument('--contexts', nargs='+', type=int, default=CONTEXTS)
    args = p.parse_args(argv)
    if args.datasets_dir is None:
        p.error('Set DATASETS_DIR or use --datasets-dir')
    if args.tokenizer is None:
        models = os.environ.get('MODELS_DIR')
        if not models:
            p.error('Set MODELS_DIR or use --tokenizer')
        args.tokenizer = Path(models)/'Qwen'/'Qwen3-8B'
    if args.max_new_tokens is None:
        args.max_new_tokens = 4096 if args.thinking else 768
    if args.max_new_tokens < 1 or any(c < 1 for c in args.contexts):
        p.error('Token budgets must be positive')
    args.contexts = sorted(set(args.contexts))
    return args


def main(argv=None):
    args = arguments(argv)
    try:
        root = args.datasets_dir.expanduser().resolve()
        audit = (root/'raw_gh_logs'/'audit').resolve()
        if not audit.is_relative_to(root/'raw_gh_logs'):
            raise ValueError('audit directory must be under raw_gh_logs')
        manifest_path = audit/'manifest.jsonl'
        teacher_path = audit/'teacher-metadata.jsonl'
        source_hashes = dict(manifest=sha(manifest_path.read_bytes()),
                             teacherMetadata=sha(teacher_path.read_bytes()))
        manifest = read_jsonl(manifest_path, 'id')
        teacher = read_jsonl(teacher_path, 'sampleId')
        unique_runs = validate_run_selection(manifest)
        if manifest.keys() != teacher.keys():
            raise ValueError('Manifest and teacher metadata IDs disagree; rerun 002')
        if not manifest:
            raise ValueError('Empty selected manifest; rerun 002 with eligible logs')
        prompt_path = args.prompt.expanduser().resolve()
        prompt = prompt_path.read_text(encoding='utf-8')
        capabilities = json.loads(args.local_fix_capabilities.expanduser().read_text(encoding='utf-8')) if args.local_fix_capabilities else {}
        if not isinstance(capabilities, dict) or any(not isinstance(v, list) for v in capabilities.values()):
            raise ValueError('Capabilities must map sample IDs to lists')
        tokenizer_path = args.tokenizer.expanduser().resolve()
        if not tokenizer_path.is_dir():
            raise ValueError(f'Local tokenizer directory not found: {tokenizer_path}')
        os.environ['HF_HUB_OFFLINE'] = '1'
        os.environ['TRANSFORMERS_OFFLINE'] = '1'
        os.environ['HF_HUB_DISABLE_TELEMETRY'] = '1'
        import transformers
        from transformers import AutoTokenizer
        tokenizer = AutoTokenizer.from_pretrained(tokenizer_path, local_files_only=True, trust_remote_code=False)
        if not tokenizer.chat_template:
            raise ValueError('Tokenizer lacks a chat template')
        args.prompt_tokens = count(tokenizer, prompt)
        provenance = dict(samplePolicy='one_job_per_repository_run', uniqueRuns=unique_runs,
                          sourceManifest=str(manifest_path), sourceTeacherMetadata=str(teacher_path),
                          sourceHashes=source_hashes,
                          tokenizerPath=str(tokenizer_path), transformersVersion=transformers.__version__,
                          tokenizerModelMaxLength=tokenizer.model_max_length,
                          tokenizerFilesSha256={p.name: sha(p.read_bytes()) for p in sorted(tokenizer_path.iterdir())
                                                if p.is_file() and p.name in ('tokenizer.json','tokenizer_config.json','vocab.json','merges.txt','chat_template.jinja','special_tokens_map.json','added_tokens.json')},
                          promptPath=str(prompt_path), promptSha256=sha(prompt.encode('utf-8')), promptTokens=args.prompt_tokens,
                          thinking=args.thinking, firstTriage=args.first_triage, maxNewTokens=args.max_new_tokens,
                          capabilitiesSha256=sha(compact(capabilities).encode('utf-8')), contexts=args.contexts)
        rows = []
        for i, (sid, row) in enumerate(manifest.items(), 1):
            rows.append(measure(row, teacher[sid].get('metadata'), root, tokenizer, prompt, args, capabilities))
            if i % 25 == 0 or i == len(manifest):
                print(f'Analizadas {i}/{len(manifest)} muestras', file=sys.stderr, flush=True)
        if source_hashes != dict(manifest=sha(manifest_path.read_bytes()),
                                 teacherMetadata=sha(teacher_path.read_bytes())):
            raise ValueError('Input manifests changed during token audit; rerun with stable input')
        report = report_for(rows, args, provenance)
        atomic_write(audit/'token-manifest.jsonl', ''.join(compact(r)+'\n' for r in rows))
        atomic_write(audit/'token-audit.json', json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)+'\n')
        atomic_write(audit/'token-audit.md', markdown(report))
        print(f"Medidas: {report['summary']['measured']}/{len(rows)} | prompt: {args.prompt_tokens} tokens | {audit}")
        return 2 if report['summary']['unmeasurable'] else 0
    except (OSError, ValueError, KeyError, TypeError, ImportError) as exc:
        print(f'Error: {type(exc).__name__}: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
