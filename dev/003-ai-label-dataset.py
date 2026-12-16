#!/usr/bin/env python3
"""Offline Qwen3 teacher for the manifest produced by 002-audit-raw-dataset.py.

Place in data/. One AnnotationRecord JSON per sample, never overwritten.
Python 3.10+; GGUF uses llama-cpp-python, BF16 uses torch and Transformers.
See --help for the policy scenario, context limits and selection options.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

DATA = Path(__file__).resolve().parent
CAUSES = {'flaky', 'lint', 'type', 'test', 'build', 'infra', 'unknown'}
ACTIONS = {'retry', 'local-fix', 'escalate', 'needs-human'}
SCHEMA_VERSION = '1.0'
SIZES = ('0.6B', '1.7B', '4B', '8B', '14B')
SHAPES = {'0.6B': (1024, 28), '1.7B': (2048, 28), '4B': (2560, 36),
          '8B': (4096, 36), '14B': (5120, 40)}
DIAGNOSTIC = re.compile(
    r'##\[error\]|::error\b|\berror(?:\[E\d+\]|\s+TS\d+|:|\b)|'
    r'\bfatal\b|\b\w*Exception\b|\b\w+Error\b|\bFAIL(?:ED|URE)?\b|'
    r'\bpanic(?:ked)?\b|\btraceback\b|\bassertion\b|\b(?:timeout|timed out)\b|'
    r'\b(?:ECONNRESET|ETIMEDOUT|ENOTFOUND|EAI_AGAIN|ERR_PNPM_\w+)\b|'
    r'\b(?:exit code|exited with|out of memory|permission denied|code style issues)\b', re.I)


def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')


def sha(data):
    return hashlib.sha256(data).hexdigest()


def dump(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(',', ':'), allow_nan=False)


def payload_json(obj):
    # Escape model control-token spellings inside untrusted JSON without changing
    # its decoded content or the original line coordinates.
    return dump(obj).replace('<|', r'\u003c|').replace('<think>', r'\u003cthink>').replace('</think>', r'\u003c/think>')


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f'Duplicate JSON key: {key}')
        result[key] = value
    return result


def parse_json(text):
    def invalid_constant(value):
        raise ValueError(f'Invalid JSON constant: {value}')
    return json.loads(text, object_pairs_hook=unique_object, parse_constant=invalid_constant)


def read_json(path):
    return parse_json(path.read_text(encoding='utf-8'))


def safe_path(root, path):
    path = path.resolve()
    if not path.is_relative_to(root):
        raise ValueError(f'Path outside dataset root: {path}')
    return path


def manifest_rows(path):
    ids = set()
    with path.open(encoding='utf-8') as file:
        for number, line in enumerate(file, 1):
            if not line.strip():
                continue
            row = parse_json(line)
            if not isinstance(row, dict) or not isinstance(row.get('id'), str) or not row['id']:
                raise ValueError(f'Invalid manifest row {number}')
            if row['id'] in ids:
                raise ValueError(f'Duplicate manifest id: {row["id"]}')
            ids.add(row['id'])
            yield row


def existing_ids(directory):
    result = set()
    for path in sorted(directory.glob('*.json')):
        record = read_json(path)
        if not isinstance(record, dict) or not isinstance(record.get('sampleId'), str) or not record['sampleId']:
            raise ValueError(f'Existing JSON has no sampleId: {path}')
        if record['sampleId'] in result:
            raise ValueError(f'Multiple existing records for {record["sampleId"]}')
        result.add(record['sampleId'])
    return result


def identity(row):
    return (row.get('repo'), row.get('runId'), row.get('runAttempt'), row.get('jobId'))


def select_rows(rows, args, existing, stats):
    # Prefer the hierarchical copy of a job; never collapse different jobs merely
    # because their log hashes match (the metadata can be different).
    rows = sorted(rows, key=lambda r: (r.get('storageLayout') == 'legacy', r['id']))
    allowed = {'valid', 'suspect'} if args.include_suspect else {'valid'}
    selected, seen = [], set()
    existing_jobs = {identity(r) for r in rows if r['id'] in existing}
    requested = set(args.sample_id or [])
    if requested - {r['id'] for r in rows}:
        raise ValueError('Unknown --sample-id: ' + ', '.join(sorted(requested - {r['id'] for r in rows})))
    for row in rows:
        if requested and row['id'] not in requested:
            continue
        if args.repo and row.get('repo', '').lower() != args.repo.lower():
            continue
        if row.get('validationStatus') not in allowed:
            stats['ineligible'] += 1
            continue
        key = identity(row)
        if row['id'] in existing or key in existing_jobs:
            stats['existing'] += 1
            continue
        if key in seen:
            stats['duplicateJob'] += 1
            continue
        seen.add(key)
        selected.append(row)
    return selected[:args.limit] if args.limit is not None else selected


def raw_lines(row, root):
    path = safe_path(root, root / row['rawPath'])
    raw_root = (root / 'raw_gh_logs').resolve()
    if not path.is_relative_to(raw_root):
        raise ValueError('rawPath must be inside raw_gh_logs')
    raw = path.read_bytes()
    if not row.get('sha256') or sha(raw) != row['sha256']:
        raise ValueError('Log SHA-256 differs from manifest; rerun the audit')
    # Match the auditor: physical LF-delimited lines, CRLF is one line, no
    # phantom extra line at EOF. Do not use str.splitlines() (CR, VT, etc.).
    parts = raw.split(b'\n')
    if parts and parts[-1] == b'':
        parts.pop()
    lines = [p.removesuffix(b'\r').decode('utf-8') for p in parts]
    if not lines or len(lines) != row.get('lines'):
        raise ValueError('Log line count differs from manifest')
    return lines


def metadata(row, root, args, capabilities):
    repo = row['repo']
    if not re.fullmatch(r'[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+', repo) or repo.split('/')[1] in ('.', '..'):
        raise ValueError('Invalid repo in manifest')
    if any(type(row.get(k)) is not int or row[k] < 1 for k in ('runId', 'runAttempt', 'jobId')):
        raise ValueError('Invalid run/attempt/job identity')
    run = safe_path(root, root / 'raw_gh_logs' / repo / 'runs' / str(row['runId']))
    attempt = run / 'attempts' / str(row['runAttempt'])
    job = attempt / 'failed_jobs' / str(row['jobId'])
    missing = []

    def optional(path, expected):
        try:
            value = read_json(safe_path(root, path))
            if not isinstance(value, expected):
                raise ValueError('Wrong metadata type')
            return value
        except (OSError, ValueError):
            missing.append(path.name)
            return None

    def fields(obj, keys):
        return {k: obj[k] for k in keys if k in obj} if isinstance(obj, dict) else None

    raw_job = optional(job / 'job.json', dict)
    if raw_job is None:
        all_jobs = optional(attempt / 'jobs.json', dict)
        if all_jobs and isinstance(all_jobs.get('jobs'), list):
            raw_job = next((j for j in all_jobs['jobs'] if isinstance(j, dict) and j.get('id') == row['jobId']), None)
    if raw_job and (raw_job.get('id') != row['jobId'] or
                    any(raw_job.get(k) is not None and raw_job[k] != row[v]
                        for k, v in [('run_id', 'runId'), ('run_attempt', 'runAttempt'), ('head_sha', 'headSha')] if row.get(v) is not None)):
        raise ValueError('Job metadata identity disagrees with manifest')
    raw_run = optional(run / 'run.json', dict)
    raw_attempt = optional(attempt / 'attempt.json', dict)
    if raw_run and raw_run.get('id') != row['runId']:
        raise ValueError('Run metadata identity disagrees with manifest')
    if raw_attempt and (raw_attempt.get('id') != row['runId'] or raw_attempt.get('run_attempt') != row['runAttempt']):
        raise ValueError('Attempt metadata identity disagrees with manifest')
    annotations = optional(job / 'annotations.json', list)
    lookup = optional(run / 'workflow.lookup.json', dict)
    try:
        workflow = safe_path(root, run / 'workflow.yml').read_text(encoding='utf-8')
    except (OSError, ValueError):
        workflow = None
        missing.append('workflow.yml')
    result = {
        'repo': repo, 'ciProvider': 'github-actions', 'headSha': row.get('headSha'),
        'jobName': row.get('jobName'), 'runId': row['runId'],
        'runAttempt': row['runAttempt'], 'jobId': row['jobId'],
        'previousAttempts': [] if args.first_triage else None,
        'decisionScenario': 'synthetic first triage; not historical fact' if args.first_triage else 'prior ci-triage decisions unknown',
        'localFixCapabilities': capabilities.get(row['id'], []),
        'decisionTimeJob': fields(raw_job, ('name', 'head_sha', 'conclusion', 'started_at', 'completed_at', 'steps')),
        'retrospectiveOnly': {
            'run': fields(raw_run, ('name', 'event', 'head_sha', 'created_at', 'conclusion', 'run_attempt')),
            'attempt': fields(raw_attempt, ('name', 'head_sha', 'run_attempt', 'conclusion', 'created_at')),
            'githubRetryHistory': row.get('retryHistory'),
            'checkAnnotations': annotations,
            'historicalWorkflow': {'text': workflow, 'lookup': lookup, 'exactExecutedRevisionVerified': False},
        },
        'metadataUnavailable': missing,
    }
    return result


def model_selection(args):
    """Resolve format and size, without downloading or guessing a custom path."""
    explicit = args.model_path.expanduser().resolve() if args.model_path else None
    inferred_format = ('gguf' if explicit.suffix.lower() == '.gguf' else 'bf16') if explicit else None
    match = re.search(r'qwen3-(0\.6b|1\.7b|4b|8b|14b)(?=[-./]|$)', str(explicit), re.I) if explicit else None
    inferred_size = match.group(1).upper() if match else None
    if args.model_format and inferred_format and args.model_format != inferred_format:
        raise ValueError('--model-format conflicts with --model-path')
    if args.model_size and inferred_size and args.model_size != inferred_size:
        raise ValueError('--model-size conflicts with --model-path')
    args.model_format = args.model_format or inferred_format or 'gguf'
    args.model_size = args.model_size or inferred_size or '8B'
    if args.model_format == 'gguf' and (args.load_in_4bit or args.dtype != 'auto'):
        raise ValueError('GGUF is already quantized; --dtype and --load-in-4bit are Transformers-only')
    if args.model_format == 'bf16' and args.n_gpu_layers is not None:
        raise ValueError('--n-gpu-layers is GGUF-only')
    if args.device == 'cpu' and args.n_gpu_layers not in (None, 0):
        raise ValueError('--device cpu requires --n-gpu-layers 0')
    return explicit


def discover_model(args):
    explicit = model_selection(args)
    name = f'Qwen3-{args.model_size}'
    def is_checkpoint(path):
        return (path / 'config.json').is_file() and (path / 'tokenizer_config.json').is_file() and any(path.glob('*.safetensors'))
    def valid(path):
        if args.model_format == 'bf16':
            return is_checkpoint(path)
        return path.is_file() and path.suffix.lower() == '.gguf' and 'q4_k_m' in path.name.lower()
    if explicit:
        if not valid(explicit):
            raise ValueError(f'Invalid local {args.model_format} model (GGUF requires Q4_K_M): {explicit}')
        return explicit
    env = os.environ.get('MODELS_DIR')
    if not env:
        raise ValueError('Set MODELS_DIR or pass --model-path')
    root = Path(env).expanduser().resolve()
    if not root.is_dir():
        raise ValueError(f'MODELS_DIR not found: {root}')
    folder = name + ('-GGUF' if args.model_format == 'gguf' else '')
    directories = [root / 'Qwen' / folder, root / folder, root,
                   *root.glob(f'**/models--Qwen--{folder}/snapshots/*')]
    # Prefer the exact local-dir layout, then cache. Never silently choose among snapshots.
    candidates = set()
    for directory in directories:
        if args.model_format == 'bf16':
            if is_checkpoint(directory):
                cfg = read_json(directory/'config.json')
                if cfg.get('model_type') == 'qwen3' and (cfg.get('hidden_size'), cfg.get('num_hidden_layers')) == SHAPES[args.model_size]:
                    candidates.add(directory.resolve())
        else:
            for path in directory.glob('*.gguf'):
                if valid(path) and re.fullmatch(re.escape(name) + r'-Q4_K_M(?:-00001-of-\d{5})?\.gguf', path.name, re.I):
                    candidates.add(path.resolve())
    if len(candidates) != 1:
        raise ValueError(f'Expected exactly one local {folder} model; pass --model-path. Candidates: ' + ', '.join(map(str, sorted(candidates))))
    return candidates.pop()


def model_identity(path, args, teacher):
    name = f'Qwen/Qwen3-{args.model_size}'
    if args.model_format == 'gguf':
        return name + '-GGUF/Q4_K_M'
    return name + ('/NF4' if args.load_in_4bit else '/' + teacher.dtype)


def messages_for(prompt, payload, retry=False):
    return [{'role': 'system', 'content': prompt + ('\nReturn only a valid JSON object matching the exact output contract.' if retry else '')},
            {'role': 'user', 'content': payload_json(payload)}]


def qwen_chat_text(prompt, payload, thinking, retry=False):
    # Equivalent to the original Qwen3 chat template for two plain messages,
    # no tools or conversation history; never use a generic Llama chat template.
    text = ''.join(f'<|im_start|>{m["role"]}\n{m["content"]}<|im_end|>\n' for m in messages_for(prompt, payload, retry))
    return text + '<|im_start|>assistant\n' + ('' if thinking else '<think>\n\n</think>\n\n')


class GGUFTeacher:
    def __init__(self, path, args):
        import llama_cpp
        self.args = args
        self.dtype = 'Q4_K_M'
        self.context = args.context_tokens
        self.budget = self.context - args.max_new_tokens
        supported = bool(llama_cpp.llama_supports_gpu_offload())
        layers = args.n_gpu_layers
        if layers is None:
            layers = 0 if args.device == 'cpu' or (args.device == 'auto' and not supported) else -1
        if layers != 0 and not supported:
            raise ValueError('llama-cpp-python has no GPU offload support; install a CUDA build or use --device cpu')
        if args.device in ('cuda', 'mps') and layers == 0:
            raise ValueError('GPU requested but --n-gpu-layers is 0')
        self.device = 'cpu' if layers == 0 else 'gpu-offload'
        self.n_gpu_layers = layers
        self.n_batch = min(args.n_batch, self.context)
        if args.device == 'auto' and layers == 0:
            print('GGUF: no GPU offload selected; using CPU.', file=sys.stderr, flush=True)
        print(f'Model: {path} | backend=llama.cpp | n_gpu_layers={layers} | context={self.context}', file=sys.stderr, flush=True)
        options = dict(model_path=str(path), n_ctx=self.context, n_gpu_layers=layers,
                       n_batch=self.n_batch, n_ubatch=min(128, self.n_batch), seed=args.seed,
                       verbose=True)
        if args.n_threads is not None:
            options['n_threads'] = args.n_threads
        self.model = llama_cpp.Llama(**options)
        meta = self.model.metadata
        if meta.get('general.architecture') != 'qwen3':
            raise ValueError('GGUF must contain an original dense Qwen3 model')
        shape = (int(meta.get('qwen3.embedding_length', -1)), int(meta.get('qwen3.block_count', -1)))
        if shape != SHAPES[args.model_size]:
            raise ValueError(f'GGUF architecture size does not match --model-size {args.model_size}: {shape}')
        if int(meta.get('general.file_type', -1)) != 15:
            raise ValueError('GGUF metadata must identify Q4_K_M (file type 15)')
        self.context = self.model.n_ctx()
        self.budget = self.context - args.max_new_tokens
        self.stop_ids = {self.model.token_eos(), self.special_id('<|im_end|>'), self.special_id('<|endoftext|>')}
        self.think_end = self.special_id('</think>')
        self.provenance = {'backend': 'llama.cpp', 'backendVersion': getattr(llama_cpp, '__version__', None),
                           'ggufBytes': path.stat().st_size, 'ggufMetadataSha256': sha(dump(meta).encode()),
                           'nGpuLayers': layers, 'nBatch': self.n_batch, 'nThreads': args.n_threads,
                           'requestedDevice': args.device}

    def special_id(self, text):
        tokens = self.model.tokenize(text.encode(), add_bos=False, special=True)
        if len(tokens) != 1:
            raise ValueError(f'Unexpected Qwen3 special token encoding: {text}')
        return tokens[0]

    def count_text(self, text):
        return len(self.model.tokenize(text.encode('utf-8'), add_bos=False, special=False))

    def encode(self, prompt, payload, retry=False):
        return self.model.tokenize(qwen_chat_text(prompt, payload, self.args.thinking, retry).encode('utf-8'),
                                   add_bos=False, special=True)

    def count(self, prompt, payload):
        return len(self.encode(prompt, payload))

    def generate(self, prompt, payload, seed, retry):
        tokens = self.encode(prompt, payload, retry)
        if len(tokens) > self.budget:
            raise ValueError('Rendered prompt exceeds input token budget')
        self.model.set_seed(seed)
        output = []
        generator = self.model.generate(tokens, reset=True, temp=0.6 if self.args.thinking else 0.7,
                                        top_p=0.95 if self.args.thinking else 0.8, top_k=20,
                                        min_p=0.0, repeat_penalty=1.0)
        try:
            for token in generator:
                if token in self.stop_ids:
                    break
                output.append(token)
                if len(output) >= self.args.max_new_tokens:
                    break
        finally:
            generator.close()
        if self.args.thinking:
            if self.think_end not in output:
                raise ValueError('Thinking did not finish within generation budget')
            output = output[output.index(self.think_end)+1:]
        return self.model.detokenize(output, special=True).decode('utf-8', errors='strict').strip()

    def clear_cache(self):
        self.model.reset()


class TransformersTeacher:
    def __init__(self, path, args):
        # Must precede imports: no automatic downloads, no remote model code.
        os.environ['HF_HUB_OFFLINE'] = '1'
        os.environ['TRANSFORMERS_OFFLINE'] = '1'
        os.environ['HF_HUB_DISABLE_TELEMETRY'] = '1'
        import torch
        import transformers
        from transformers import AutoConfig, AutoModelForCausalLM, AutoTokenizer, set_seed
        self.torch, self.set_seed = torch, set_seed
        cfg = AutoConfig.from_pretrained(path, local_files_only=True, trust_remote_code=False)
        if cfg.model_type != 'qwen3' or (cfg.hidden_size, cfg.num_hidden_layers) != SHAPES[args.model_size]:
            raise ValueError(f'Expected standard Qwen3-{args.model_size} architecture')
        self.tokenizer = AutoTokenizer.from_pretrained(path, local_files_only=True, trust_remote_code=False)
        self.args = args
        self.device = args.device
        if self.device == 'auto':
            self.device = 'cuda' if torch.cuda.is_available() else ('mps' if torch.backends.mps.is_available() else 'cpu')
        if self.device == 'cuda' and not torch.cuda.is_available():
            raise ValueError('CUDA is unavailable')
        if self.device == 'mps' and not torch.backends.mps.is_available():
            raise ValueError('MPS is unavailable')
        dtype = args.dtype
        if dtype == 'auto':
            dtype = ('bfloat16' if torch.cuda.is_bf16_supported() else 'float16') if self.device == 'cuda' else ('float16' if self.device == 'mps' else 'bfloat16')
        self.dtype = dtype
        self.context = min(args.context_tokens, int(getattr(cfg, 'max_position_embeddings', 32768)), 32768)
        self.budget = self.context - args.max_new_tokens
        if self.budget <= 0:
            raise ValueError('Context must exceed output token reservation')
        print(f'Model: {path} | device={self.device} | dtype={dtype} | context={self.context}', file=sys.stderr, flush=True)
        load_options = {}
        if args.load_in_4bit:
            if self.device != 'cuda':
                raise ValueError('--load-in-4bit in this script requires CUDA and bitsandbytes')
            from transformers import BitsAndBytesConfig
            load_options['quantization_config'] = BitsAndBytesConfig(
                load_in_4bit=True, bnb_4bit_quant_type='nf4',
                bnb_4bit_use_double_quant=True, bnb_4bit_compute_dtype=getattr(torch, dtype))
        self.model = AutoModelForCausalLM.from_pretrained(
            path, local_files_only=True, trust_remote_code=False, use_safetensors=True,
            **{('dtype' if tuple(int(x) for x in re.findall(r'\d+', transformers.__version__)[:2]) >= (4, 56) else 'torch_dtype'): getattr(torch, dtype)},
            device_map={'': self.device}, low_cpu_mem_usage=True,
            **load_options).eval()
        self.provenance = {'backend': 'transformers', 'backendVersion': transformers.__version__,
                           'torchVersion': str(torch.__version__), 'modelConfigSha256': sha((path/'config.json').read_bytes())}

    def clear_cache(self):
        if self.device == 'cuda':
            self.torch.cuda.empty_cache()
        elif self.device == 'mps':
            self.torch.mps.empty_cache()

    def count_text(self, text):
        return len(self.tokenizer.encode(text, add_special_tokens=False))

    def encode(self, prompt, payload, retry=False):
        messages = messages_for(prompt, payload, retry)
        # Tokenize directly from the official chat template; no double BOS/EOS.
        return self.tokenizer.apply_chat_template(messages, tokenize=True, add_generation_prompt=True,
                                                  enable_thinking=self.args.thinking, return_tensors='pt', return_dict=True)

    def count(self, prompt, payload):
        return int(self.encode(prompt, payload)['input_ids'].shape[-1])

    def generate(self, prompt, payload, seed, retry):
        inputs = self.encode(prompt, payload, retry)
        length = inputs['input_ids'].shape[-1]
        if length > self.budget:
            raise ValueError('Rendered prompt exceeds input token budget')
        self.set_seed(seed)
        inputs = {k: v.to(self.device) for k, v in inputs.items()}
        with self.torch.inference_mode():
            outputs = self.model.generate(**inputs, max_new_tokens=self.args.max_new_tokens,
                                          do_sample=True, temperature=0.6 if self.args.thinking else 0.7,
                                          top_p=0.95 if self.args.thinking else 0.8, top_k=20,
                                          pad_token_id=self.tokenizer.pad_token_id if self.tokenizer.pad_token_id is not None else self.tokenizer.eos_token_id)
        generated = outputs[0, length:]
        # Qwen thinking content precedes </think>. Remove only that section,
        # never extract a convenient JSON substring from arbitrary output.
        if self.args.thinking:
            end_id = self.tokenizer.convert_tokens_to_ids('</think>')
            ids = generated.tolist()
            if end_id not in ids:
                raise ValueError('Thinking did not finish within generation budget')
            generated = ids[ids.index(end_id) + 1:]
        return self.tokenizer.decode(generated, skip_special_tokens=True).strip()


def build_input(teacher, prompt, lines, meta, oversize):
    # Reserve room for the format reminder used on a failed generation.
    budget = teacher.budget - 64
    def payload(ids):
        return {'log': '\n'.join(f'{i} | {lines[i-1]}' for i in ids), 'metadata': meta}
    # Full log first. Avoid tokenizing an enormous payload that cannot plausibly
    # fit; character length is only a conservative performance heuristic here.
    all_ids = range(1, len(lines) + 1)
    full = payload(all_ids)
    meta['logCoverage'] = {'originalLineCount': len(lines), 'mode': 'full', 'visibleLineCount': len(lines)}
    full_count = teacher.count(prompt, full) if len(full['log']) <= budget * 40 else None
    if full_count is not None and full_count <= budget:
        return full, set(all_ids), full_count, 'full'
    if oversize == 'skip':
        raise ValueError('Full input exceeds context budget (or conservative size guard); increase --context-tokens or explicitly use --oversize excerpt')
    # Explicit, deterministic reduction, NOT RTK. Preserve original IDs, include
    # head/tail and diagnostic neighborhoods. Never claim that gaps are harmless.
    retrospective = meta['retrospectiveOnly']
    meta['omittedMetadataForBudget'] = []
    meta['logCoverage'] = {'originalLineCount': len(lines), 'mode': 'excerpt', 'visibleLineCount': 0,
                           'warning': 'Unshown lines may contain other blocking diagnostics. Do not assume their absence. For excerpts, retry and local-fix are disallowed by this benchmark policy.'}
    for key in ('historicalWorkflow', 'checkAnnotations', 'run', 'attempt', 'githubRetryHistory'):
        if teacher.count(prompt, payload([])) <= budget // 2:
            break
        if retrospective.get(key) is not None:
            retrospective[key] = None
            meta['omittedMetadataForBudget'].append(key)
    if teacher.count(prompt, payload([])) >= budget:
        raise ValueError('Metadata and prompt alone exceed context budget')
    n = len(lines)
    priority = []
    seen = set()
    def add(i):
        if 1 <= i <= n and i not in seen:
            seen.add(i)
            priority.append(i)
    # Head/tail first, then diagnostic lines from both ends, then neighbors,
    # then remaining tail. Large single lines are omitted, never truncated.
    for i in range(1, min(n, 30) + 1):
        add(i)
    for i in range(n, max(0, n-80), -1):
        add(i)
    hits = [i for i, line in enumerate(lines, 1) if DIAGNOSTIC.search(line)]
    ordered = []
    left, right = 0, len(hits)-1
    while left <= right:
        ordered.append(hits[right]); right -= 1
        if left <= right:
            ordered.append(hits[left]); left += 1
    for i in ordered:
        add(i)
    for i in ordered:
        for delta in (-1, 1, -2, 2, -3, 3, 4, 5):
            add(i + delta)
    for i in range(n, 0, -1):
        add(i)
    # Estimate per-line cost then verify actual complete chat-template length.
    available = budget - teacher.count(prompt, payload([]))
    chosen = []
    for i in priority:
        text = f'{i} | {lines[i-1]}\n'
        if len(text) > max(1, available) * 40:
            continue
        cost = teacher.count_text(dump(text)) + 2
        if cost <= available:
            chosen.append(i)
            available -= cost
        if available < 12:
            break
    while chosen:
        meta['logCoverage']['visibleLineCount'] = len(chosen)
        candidate = payload(sorted(chosen))
        count = teacher.count(prompt, candidate)
        if count <= budget:
            if len(chosen) == n:
                # Metadata was potentially reduced, but the log itself is full.
                meta['logCoverage']['mode'] = 'full'
                meta['logCoverage'].pop('warning', None)
                candidate = payload(sorted(chosen))
                count = teacher.count(prompt, candidate)
                if count <= budget:
                    return candidate, set(chosen), count, 'full'
                meta['logCoverage']['mode'] = 'excerpt'
                meta['logCoverage']['warning'] = 'Unshown lines may contain other blocking diagnostics. For excerpts, retry and local-fix are disallowed.'
            else:
                return candidate, set(chosen), count, 'excerpt'
        chosen = chosen[:max(0, len(chosen) - max(1, len(chosen)//10))]
    raise ValueError('No log lines fit in the context budget')


def validate(text, visible, meta):
    obj = parse_json(text)
    if not isinstance(obj, dict) or set(obj) != {'cause', 'action', 'rootCause', 'evidenceLines'}:
        raise ValueError('Expected exactly four annotation fields')
    cause, action, root, evidence = (obj[k] for k in ('cause', 'action', 'rootCause', 'evidenceLines'))
    if not isinstance(cause, str) or cause not in CAUSES or not isinstance(action, str) or action not in ACTIONS:
        raise ValueError('Invalid cause/action enum')
    if root is not None and (not isinstance(root, str) or not root.strip() or len(root) > 500):
        raise ValueError('Invalid rootCause')
    if not isinstance(evidence, list) or len(evidence) > 20 or any(type(i) is not int or i <= 0 or i not in visible for i in evidence):
        raise ValueError('Invalid evidenceLines: must refer to supplied original lines')
    if evidence != sorted(set(evidence)):
        raise ValueError('evidenceLines must be unique and sorted')
    if action == 'retry':
        history = meta.get('previousAttempts')
        head = meta.get('headSha')
        if cause not in {'flaky', 'infra'} or not isinstance(history, list) or (history and not head) or any(p.get('action') == 'retry' and p.get('headSha') == head for p in history):
            raise ValueError('Retry violates the action policy')
    if action == 'local-fix' and (cause != 'lint' or not meta.get('localFixCapabilities')):
        raise ValueError('Local-fix violates the action policy')
    # Partial visibility cannot establish that all blocking failures are covered.
    if meta['logCoverage']['mode'] != 'full' and action in {'retry', 'local-fix'}:
        raise ValueError('Cheap action not accepted for an excerpt; use escalate when other failures may be hidden')
    return obj


def atomic_new(path, obj):
    # Atomic publication without replacing a pre-existing human/teacher record.
    fd, name = tempfile.mkstemp(prefix='.annotation-', suffix='.tmp', dir=path.parent)
    tmp = Path(name)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as file:
            json.dump(obj, file, ensure_ascii=False, indent=2, allow_nan=False)
            file.write('\n'); file.flush(); os.fsync(file.fileno())
        os.link(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def record_path(directory, sample_id):
    slug = re.sub(r'[^A-Za-z0-9_.-]+', '_', sample_id)[:100]
    return directory / f'{slug}-{sha(sample_id.encode())[:16]}.json'


def append_event(path, event):
    with path.open('a', encoding='utf-8') as file:
        file.write(dump(event) + '\n')


def arguments(argv=None):

    DATASETS_DIR = Path(os.environ["DATASETS_DIR"]).expanduser()
    RAW_DIR = DATASETS_DIR / "raw_gh_logs"

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', type=Path, default=RAW_DIR / "audit" / "manifest.jsonl")
    parser.add_argument('--prompt', type=Path, default=DATA/'prompts/AI_GEN_LABELING_PROMPT_v1.md')
    parser.add_argument('--prompt-version', help='Defaults to vN inferred from prompt filename')
    parser.add_argument('--output-dir', type=Path, default=RAW_DIR / "annotations")
    parser.add_argument('--datasets-dir', type=Path, help='Defaults to DATASETS_DIR')
    parser.add_argument('--model-size', choices=SIZES, help='Qwen3 size (default 8B)')
    parser.add_argument('--model-format', choices=['bf16','gguf'], help='Local model format (default gguf = Q4_K_M)')
    parser.add_argument('--model-path', type=Path, help='Exact local HF checkpoint directory or Q4_K_M GGUF file; otherwise use MODELS_DIR')
    parser.add_argument('--model-name', help='Optional explicit provenance name; default derived from selected model and precision')
    parser.add_argument('--n-gpu-layers', type=int, help='GGUF: -1 all layers, 0 CPU, positive partial GPU offload')
    parser.add_argument('--n-batch', type=int, default=256, help='GGUF prompt evaluation batch size')
    parser.add_argument('--n-threads', type=int, help='GGUF CPU threads')
    parser.add_argument('--device', choices=['auto','cuda','mps','cpu'], default='auto')
    parser.add_argument('--dtype', choices=['auto','float16','bfloat16','float32'], default='auto')
    parser.add_argument('--load-in-4bit', action='store_true', help='Optional NF4 quantization at load time (CUDA + bitsandbytes)')
    parser.add_argument('--context-tokens', type=int, default=16384, help='Total context incl. generation; max 32768')
    parser.add_argument('--max-new-tokens', type=int, default=None, help='Default 768, or 4096 with --thinking')
    parser.add_argument('--thinking', action='store_true', help='Enable Qwen3 thinking (slower; more output budget)')
    parser.add_argument('--oversize', choices=['skip','excerpt'], default='skip', help='Default: never silently reduce oversized input')
    parser.add_argument('--first-triage', action='store_true', help='Explicit synthetic scenario: previousAttempts=[]; otherwise null')
    parser.add_argument('--local-fix-capabilities', type=Path, help='JSON object mapping exact sampleId to list of verified local capabilities')
    parser.add_argument('--include-suspect', action='store_true', help='Include readable suspect rows; invalid rows always excluded')
    parser.add_argument('--repo', help='Filter by owner/repo')
    parser.add_argument('--sample-id', action='append', help='Exact manifest id; repeatable')
    parser.add_argument('--limit', type=int, help='Maximum pending samples to attempt, not number of successes')
    parser.add_argument('--attempts', type=int, default=2, help='Generation attempts per sample')
    parser.add_argument('--seed', type=int, default=42)
    parser.add_argument('--dry-run', action='store_true', help='Show selection without loading model or writing records')
    args = parser.parse_args(argv)
    if args.n_gpu_layers is not None and args.n_gpu_layers < -1:
        parser.error('--n-gpu-layers must be -1 or nonnegative')
    if args.n_batch < 1 or (args.n_threads is not None and args.n_threads < 1):
        parser.error('--n-batch and --n-threads must be positive')
    if args.max_new_tokens is None:
        args.max_new_tokens = 4096 if args.thinking else 768
    if not 1024 <= args.context_tokens <= 32768 or not 128 <= args.max_new_tokens < args.context_tokens-128:
        parser.error('Invalid context/output token limits')
    if args.attempts < 1 or (args.limit is not None and args.limit < 1):
        parser.error('--attempts and --limit must be positive')
    return args


def main(argv=None):
    args = arguments(argv)
    stats = dict(ineligible=0, existing=0, duplicateJob=0, saved=0, failed=0)
    try:
        output = args.output_dir.expanduser().resolve()
        root_arg = args.datasets_dir or os.environ.get('DATASETS_DIR')
        if not root_arg:
            raise ValueError('Set DATASETS_DIR or pass --datasets-dir')
        root = Path(root_arg).expanduser().resolve()
        if not (root/'raw_gh_logs').is_dir():
            raise ValueError(f'Missing raw_gh_logs under {root}')
        raw_root = (root/'raw_gh_logs').resolve()
        annotations_root = raw_root / 'annotations'
        if (output.is_relative_to(raw_root)
            and not output.is_relative_to(annotations_root)):
            raise ValueError('Output inside raw_gh_logs must be under annotations/')
        prompt_path = args.prompt.expanduser().resolve()
        prompt = prompt_path.read_text(encoding='utf-8')
        version_match = re.search(r'_(v\d+(?:\.\d+)*)$', prompt_path.stem)
        version = args.prompt_version or (version_match.group(1) if version_match else None)
        if version is None:
            raise ValueError('Cannot infer prompt version; pass --prompt-version')
        if '## Actions' not in prompt or '\nTODO\n' in prompt:
            raise ValueError('Use the completed action-aware prompt, not v1')
        capabilities = read_json(args.local_fix_capabilities.expanduser()) if args.local_fix_capabilities else {}
        if not isinstance(capabilities, dict) or any(not isinstance(v, list) or any(not isinstance(x, (str, dict)) for x in v) for v in capabilities.values()):
            raise ValueError('Capabilities must map sampleId to a list of explicitly verified capabilities')
        rows = list(manifest_rows(args.manifest.expanduser()))
        selected = select_rows(rows, args, existing_ids(output), stats)
        print(f'Pending selection: {len(selected)} | skipped: {stats}', flush=True)
        if args.dry_run:
            for row in selected:
                print(f'{row["id"]} | {row["validationStatus"]} | {row.get("lines")} lines')
            return 0
        if not selected:
            return 0
        model_path = discover_model(args)
        teacher = (GGUFTeacher if args.model_format == 'gguf' else TransformersTeacher)(model_path, args)
        args.model_name = args.model_name or model_identity(model_path, args, teacher)
        output.mkdir(parents=True, exist_ok=True)
        # Provenance separate from AnnotationRecord: keep its exact requested schema.
        journal = output.parent / f'{output.name}-runs.jsonl'
        prompt_hash = sha(prompt.encode('utf-8'))
        for index, row in enumerate(selected, 1):
            sid = row['id']
            print(f'[{index}/{len(selected)}] {sid}', flush=True)
            event = {'sampleId': sid, 'createdAt': now(), 'modelName': args.model_name,
                     'modelPath': str(model_path), 'modelSize': args.model_size, 'modelFormat': args.model_format,
                     **teacher.provenance,
                     'promptVersion': version, 'promptSha256': prompt_hash, 'logSha256': row.get('sha256'),
                     'firstTriageScenario': args.first_triage, 'device': teacher.device, 'dtype': teacher.dtype,
                     'contextTokens': teacher.context, 'maxNewTokens': args.max_new_tokens, 'thinking': args.thinking,
                     'loadIn4bit': args.load_in_4bit}
            start = time.monotonic()
            try:
                lines = raw_lines(row, root)
                meta = metadata(row, root, args, capabilities)
                payload, visible, count, mode = build_input(teacher, prompt, lines, meta, args.oversize)
                event.update(inputSha256=sha(payload_json(payload).encode('utf-8')), inputTokens=count,
                             logCoverage=mode, visibleLines=len(visible), originalLines=len(lines),
                             omittedMetadata=meta.get('omittedMetadataForBudget', []),
                             metadataUnavailable=meta['metadataUnavailable'])
                errors = []
                label = None
                for attempt in range(args.attempts):
                    seed = (args.seed + int(sha(sid.encode())[:8], 16) + attempt) % (2**32)
                    try:
                        text = teacher.generate(prompt, payload, seed, retry=attempt > 0)
                        label = validate(text, visible, meta)
                        event.update(seed=seed, generationAttempt=attempt+1, responseSha256=sha(text.encode('utf-8')))
                        break
                    except ValueError as exc:
                        errors.append(str(exc)[:300])
                event['generationErrors'] = errors
                if label is None:
                    raise ValueError('No valid model response: ' + '; '.join(errors))
                record = {'schemaVersion': SCHEMA_VERSION, 'sampleId': sid, 'annotation': label,
                          'createdAt': now(), 'modelName': args.model_name, 'promptVersion': version,
                          'reviewStatus': 'unreviewed'}
                atomic_new(record_path(output, sid), record)
                stats['saved'] += 1
                event['status'] = 'saved'
                print(f'  {label["cause"]} / {label["action"]} | {count} tokens | {mode}', flush=True)
            except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
                stats['failed'] += 1
                event.update(status='failed', error=f'{type(exc).__name__}: {str(exc)[:500]}')
                print(f'  FAILED: {event["error"]}', file=sys.stderr, flush=True)
                if isinstance(exc, RuntimeError) and 'out of memory' in str(exc).lower():
                    teacher.clear_cache()
            finally:
                event['elapsedSeconds'] = round(time.monotonic()-start, 3)
                append_event(journal, event)
        print(dump(stats), flush=True)
        return 2 if stats['failed'] else 0
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, ImportError) as exc:
        print(f'Error: {type(exc).__name__}: {exc}', file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print('Interrupted. Existing annotations were preserved.', file=sys.stderr)
        return 130


if __name__ == '__main__':
    sys.exit(main())
