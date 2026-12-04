#!/usr/bin/env python3
"""Acquire raw GitHub Actions logs and P0/P1 metadata (no labeling)."""
import argparse
import base64
import json
import os
import re
import sys
from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

API = 'https://api.github.com'
FAILURE_CONCLUSIONS = {'failure', 'timed_out'}


def atomic_write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + '.part')
    try:
        temporary.write_bytes(data)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def save_json(path, data):
    atomic_write(path, (json.dumps(data, ensure_ascii=False, indent=2) + '\n').encode('utf-8'))


def pages(session, url, **params):
    params['per_page'] = 100
    while url:
        with session.get(url, params=params, timeout=30) as response:
            response.raise_for_status()
            yield response.json()
            url = response.links.get('next', {}).get('url')
        params = None


def paginate(session, url, key, **params):
    for page in pages(session, url, **params):
        yield from page[key]


def get_json(session, url, path, **params):
    with session.get(url, params=params, timeout=30) as response:
        response.raise_for_status()
        data = response.json()
    save_json(path, data)
    return data


def optional(session, directory, name, operation):
    """Record missing optional resources separately from GitHub payloads."""
    status_path = directory / f'{name}.status.json'
    try:
        operation()
    except (requests.RequestException, ValueError, KeyError) as exc:
        response = getattr(exc, 'response', None)
        status = response.status_code if response is not None else None
        if status == 401 or (status == 403 and response.headers.get('X-RateLimit-Remaining') == '0') or status == 429:
            raise
        save_json(status_path, {'status': 'unavailable' if status in (403, 404, 410) else 'error', 'http_status': status, 'error_type': type(exc).__name__})
        print(f'{name}: no disponible en {directory} ({status or type(exc).__name__})', file=sys.stderr)
    else:
        status_path.unlink(missing_ok=True)


def workflow(session, repo, run, directory):
    # The SHA is a historical lookup, not proof of the exact executed YAML
    # (e.g. pull_request_target or merge refs).
    path = run['path'].split('@', 1)[0]
    sha = run['head_sha']
    if not path.startswith('.github/workflows/'):
        raise ValueError('Unexpected workflow path')
    url = f'{API}/repos/{repo}/contents/{quote(path, safe="/")}'
    data = get_json(session, url, directory / 'workflow.contents.json', ref=sha)
    if data.get('encoding') != 'base64':
        raise ValueError('Unsupported content encoding')
    atomic_write(directory / 'workflow.yml', base64.b64decode(data['content']))
    save_json(directory / 'workflow.lookup.json', {'repo': repo, 'path': path, 'ref': sha, 'exact_executed_revision_verified': False})


def annotations(session, repo, job, directory):
    url = job.get('check_run_url', '')
    # Use the check run ID, not an arbitrary URL supplied by metadata.
    match = re.fullmatch(r'https://api\.github\.com/repos/[^/]+/[^/]+/check-runs/(\d+)', url)
    if not match:
        raise ValueError('Missing check run URL')
    url = f'{API}/repos/{repo}/check-runs/{match.group(1)}/annotations'
    all_pages = list(pages(session, url))
    save_json(directory / 'annotations.pages.json', all_pages)
    save_json(directory / 'annotations.json', [item for page in all_pages for item in page])


def download_log(session, url, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.part')
    try:
        with session.get(url, timeout=(10, 60), stream=True) as response:
            if response.status_code in (404, 410):
                save_json(path.parent / 'log.status.json', {'status': 'unavailable', 'http_status': response.status_code})
                return False
            response.raise_for_status()
            with temporary.open('wb') as file:
                for chunk in response.iter_content(chunk_size=65536):
                    file.write(chunk)
        temporary.replace(path)
        (path.parent / 'log.status.json').unlink(missing_ok=True)
        return True
    finally:
        temporary.unlink(missing_ok=True)


def temporal_windows(days, windows, until=None):
    """Return disjoint, inclusive UTC ranges, alternating recent and old."""
    if days <= 0 or windows <= 0 or windows > days:
        raise ValueError('Require 1 <= windows <= days')
    if until is None:
        end = datetime.now(timezone.utc).replace(microsecond=0)
    else:
        # --until is an inclusive UTC calendar date.
        end = datetime.strptime(until, '%Y-%m-%d').replace(tzinfo=timezone.utc)
        end += timedelta(days=1, seconds=-1)
    start = end - timedelta(days=days) + timedelta(seconds=1)
    duration = days * 86400
    ranges = []
    for i in range(windows):
        left = start + timedelta(seconds=duration * i // windows)
        right = start + timedelta(seconds=duration * (i + 1) // windows - 1)
        ranges.append(f"{left:%Y-%m-%dT%H:%M:%SZ}..{right:%Y-%m-%dT%H:%M:%SZ}")
    # With small n, visit opposite ends of the period before adjacent windows.
    ordered = []
    while ranges:
        ordered.append(ranges.pop())
        if ranges:
            ordered.append(ranges.pop(0))
    return ordered


def iter_window_logs(repo, destination, session, created, max_per_run):
    """Yield each new log, retaining the full metadata for its workflow run."""
    base = f'{API}/repos/{repo}/actions'
    # Include successful runs: earlier attempts may have failed.
    for listed in paginate(session, f'{base}/runs', 'workflow_runs',
                           status='completed', created=created):
        run_id = listed['id']
        directory = destination / 'runs' / str(run_id)
        # Fetch all job pages before selecting logs, including subsequent attempts.
        attempts = []
        for number in range(1, listed['run_attempt'] + 1):
            url = f'{base}/runs/{run_id}/attempts/{number}'
            job_pages = list(pages(session, url + '/jobs'))
            jobs = [job for page in job_pages for job in page['jobs']]
            attempts.append((number, url, job_pages, jobs))
        failed = [(number, job) for number, _, _, jobs in attempts for job in jobs if job['conclusion'] in FAILURE_CONCLUSIONS]
        if not failed:
            continue
        # Count existing eligible logs (including legacy files) towards the cap.
        # Do not delete or count them as new downloads.
        existing_count = sum(
            (directory / 'attempts' / str(number) / 'failed_jobs' / str(job['id']) / 'log.txt').exists()
            or (destination / f"{run_id}_{number}_{job['id']}.txt").exists()
            for number, job in failed
        )
        save_json(directory / 'run.listed.json', listed)
        run = get_json(session, f'{base}/runs/{run_id}', directory / 'run.json')
        # A rerun may have started while we were enumerating; don't claim a complete snapshot.
        if run['run_attempt'] != listed['run_attempt'] or run['status'] != 'completed':
            print(f'Run {run_id} cambió durante la adquisición; se omite.', file=sys.stderr)
            continue
        for number, url, job_pages, jobs in attempts:
            attempt_dir = directory / 'attempts' / str(number)
            get_json(session, url, attempt_dir / 'attempt.json')
            save_json(attempt_dir / 'jobs.pages.json', job_pages)
            save_json(attempt_dir / 'jobs.json', {'total_count': len(jobs), 'jobs': jobs})
        if not (directory / 'workflow.yml').exists():
            optional(session, directory, 'workflow', lambda: workflow(session, repo, run, directory))
        for number, job in failed:
            job_id = job['id']
            job_dir = directory / 'attempts' / str(number) / 'failed_jobs' / str(job_id)
            path = job_dir / 'log.txt'
            legacy = destination / f'{run_id}_{number}_{job_id}.txt'
            existing = path.exists() or legacy.exists()
            if existing_count >= max_per_run and not existing:
                continue
            save_json(job_dir / 'job.json', job)
            if not (job_dir / 'annotations.json').exists():
                optional(session, job_dir, 'annotations', lambda: annotations(session, repo, job, job_dir))
            if path.exists():
                continue
            if legacy.exists():
                atomic_write(path, legacy.read_bytes())
                print(f'Log anterior reutilizado: {job_id}')
                continue
            if not download_log(session, f'{base}/jobs/{job_id}/logs', path):
                print(f'Log no disponible: {job_id}', file=sys.stderr)
                continue
            existing_count += 1
            yield job


def download_logs(repo, n, destination, session, days=90, windows=6,
                  max_per_run=2, until=None):
    """Round-robin across time strata; n still means NEW logs."""
    destination.mkdir(parents=True, exist_ok=True)
    if n <= 0 or max_per_run <= 0:
        raise ValueError('n and max_per_run must be positive')
    ranges = temporal_windows(days, windows, until)
    active = deque((created, iter_window_logs(repo, destination, session, created, max_per_run))
                   for created in ranges)
    counts = dict.fromkeys(ranges, 0)
    downloaded = 0
    try:
        while active and downloaded < n:
            created, iterator = active.popleft()
            try:
                job = next(iterator)
            except StopIteration:
                print(f'Intervalo agotado: {created}', file=sys.stderr)
                continue
            except BaseException:
                iterator.close()
                raise
            active.append((created, iterator))
            downloaded += 1
            counts[created] += 1
            print(f'[{downloaded}/{n}] {job["id"]} — {job["name"]} ({created})')
    finally:
        for _, iterator in active:
            iterator.close()
        print('Distribución temporal de logs nuevos:')
        for created, count in counts.items():
            print(f'  {created}: {count}')
    return downloaded


def main():
    parser = argparse.ArgumentParser(description='Descarga logs fallidos y metadatos P0/P1 de GitHub Actions.')
    parser.add_argument('repo', help='Repositorio owner/repo')
    parser.add_argument('n', type=int, help='Número de logs nuevos que descargar')
    parser.add_argument('--days', type=int, default=90, help='Periodo de muestreo en días (por defecto: 90)')
    parser.add_argument('--windows', type=int, default=6, help='Número de intervalos temporales (por defecto: 6)')
    parser.add_argument('--max-per-run', type=int, default=2, help='Máximo de logs seleccionados por run, contando los existentes (por defecto: 2)')
    parser.add_argument('--until', help='Último día del periodo, inclusive, en UTC (YYYY-MM-DD; por defecto: ahora)')
    args = parser.parse_args()
    if not 1 <= args.windows <= args.days:
        parser.error('Se requiere 1 <= --windows <= --days')
    if args.max_per_run <= 0:
        parser.error('--max-per-run debe ser positivo')
    if args.until is not None:
        try:
            if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', args.until):
                raise ValueError('Formato inválido')
            datetime.strptime(args.until, '%Y-%m-%d')
        except ValueError:
            parser.error('--until debe ser una fecha válida YYYY-MM-DD')
    if not re.fullmatch(r'[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+', args.repo) or args.repo.split('/')[1] in ('.', '..'):
        parser.error('El repositorio debe tener formato owner/repo')
    if args.n <= 0:
        parser.error('n debe ser positivo')
    for var in ('GITHUB_TOKEN', 'DATASETS_DIR'):
        if not os.environ.get(var):
            parser.error(f'Falta la variable de entorno {var}')
    destination = Path(os.environ['DATASETS_DIR']).expanduser() / 'raw_gh_logs' / args.repo
    try:
        with requests.Session() as session:
            session.headers.update({'Authorization': f"Bearer {os.environ['GITHUB_TOKEN']}", 'Accept': 'application/vnd.github+json', 'X-GitHub-Api-Version': '2022-11-28'})
            session.mount('https://', HTTPAdapter(max_retries=Retry(total=3, backoff_factor=1, status_forcelist=(500, 502, 503, 504), allowed_methods={'GET'})))
            count = download_logs(args.repo, args.n, destination, session,
                                  days=args.days, windows=args.windows,
                                  max_per_run=args.max_per_run, until=args.until)
    except (requests.RequestException, OSError, ValueError, KeyError) as exc:
        # Avoid printing signed download URLs or credentials.
        response = getattr(exc, 'response', None)
        print(f'Error: {type(exc).__name__} (HTTP {response.status_code if response is not None else "n/a"})', file=sys.stderr)
        return 1
    print(f'Descargados {count} de {args.n} logs nuevos en {destination}')
    return 0 if count == args.n else 2


if __name__ == '__main__':
    sys.exit(main())
