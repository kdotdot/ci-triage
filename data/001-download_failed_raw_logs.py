#!/usr/bin/env python3
"""Acquire raw GitHub Actions logs and P0/P1 metadata (no labeling)."""

import argparse
import base64
import json
import os
import re
import sys
from collections import Counter, deque
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import quote

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

API = "https://api.github.com"
FAILURE_CONCLUSIONS = {"failure", "timed_out"}
# Match names, not arbitrary log content. Underscores and hyphens are separators.
LINT_NAMES = re.compile(
    r"(?<![A-Za-z0-9])(?:lint(?:ing|er)?|format(?:ting|ter)?|fmt|prettier|eslint|oxlint|biome|ruff|clippy|flake8|black|checkstyle)(?![A-Za-z0-9])",
    re.I,
)
# Generic commands may execute linters internally (e.g. npm run build/check).
LINT_GENERIC_NAMES = re.compile(
    r"(?<![A-Za-z0-9])(?:build(?:ing)?|compile|check(?:s|ing)?|validate|validation|verify|quality|analyse|analyze|analysis|ci)(?![A-Za-z0-9])",
    re.I,
)
TEST_NAMES = re.compile(
    r"(?<![A-Za-z0-9])(?:tests?|testing|e2e|end[-_ ]to[-_ ]end|playwright|vitest|jest|cypress|pytest|unittest|specs?)(?![A-Za-z0-9])",
    re.I,
)
FULL_SHA = re.compile(r"[0-9a-fA-F]{40}")


def failed_steps(job):
    return [
        step for step in (job.get("steps") or []) if step.get("conclusion") in FAILURE_CONCLUSIONS
    ]


def lint_reason(job, listed=None, workflow_id=None):
    """Return the strongest metadata hint, not a cause label."""
    if any(LINT_NAMES.search(step.get("name") or "") for step in failed_steps(job)):
        return "failed_lint_step"
    if LINT_NAMES.search(job.get("name") or ""):
        return "lint_job_name"
    listed = listed or {}
    if any(
        LINT_NAMES.search(str(value or ""))
        for value in (listed.get("name"), listed.get("path"), job.get("workflow_name"), workflow_id)
    ):
        return "lint_workflow_name"
    if any(LINT_GENERIC_NAMES.search(step.get("name") or "") for step in failed_steps(job)):
        return "generic_failed_step"
    return None


def lint_candidate(job, listed=None, workflow_id=None):
    return lint_reason(job, listed, workflow_id) is not None


def flaky_candidate(number, job, attempts, listed):
    """Find a test-related failure followed by a successful matching rerun.

    This is an acquisition heuristic, never a ground-truth flaky label.
    Require explicit equal job SHAs, unique job names, and a previously
    failed test-related step that actually succeeds in the later attempt.
    """
    name, sha = job.get("name"), job.get("head_sha")
    if not name or not isinstance(sha, str) or not FULL_SHA.fullmatch(sha):
        return False
    run_sha = listed.get("head_sha")
    if run_sha and str(run_sha).lower() != sha.lower():
        return False
    run_id = listed["id"]
    if job.get("run_id", run_id) != run_id or job.get("run_attempt", number) != number:
        return False
    # Exclude setup/cleanup failures unless the step itself is test-related.
    # For a test-named job, a generically named step (e.g. "Run checks")
    # is not sufficient: we cannot tell whether it actually executed tests.
    bad = [step for step in failed_steps(job) if TEST_NAMES.search(step.get("name") or "")]
    if not bad:
        return False
    current = next((jobs for n, _, _, jobs in attempts if n == number), [])
    if sum(j.get("name") == name for j in current) != 1:
        return False
    for n, _, _, jobs in attempts:
        if n <= number:
            continue
        matches = [j for j in jobs if j.get("name") == name]
        if len(matches) != 1:
            continue
        later = matches[0]
        later_sha = later.get("head_sha")
        if (
            not isinstance(later_sha, str)
            or later_sha.lower() != sha.lower()
            or later.get("run_id", run_id) != run_id
            or later.get("run_attempt", n) != n
            or later.get("status") != "completed"
            or later.get("conclusion") != "success"
        ):
            continue
        steps = later.get("steps") or []
        # Require at least one uniquely identified failed test step to pass.
        for step in bad:
            step_name = step.get("name")
            if sum(x.get("name") == step_name for x in (job.get("steps") or [])) != 1:
                continue
            matching = [x for x in steps if x.get("name") == step_name]
            if (
                len(matching) == 1
                and matching[0].get("status") == "completed"
                and matching[0].get("conclusion") == "success"
                and matching[0].get("started_at")
            ):
                return True
    return False


def atomic_write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".part")
    try:
        temporary.write_bytes(data)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def save_json(path, data):
    atomic_write(path, (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))


def pages(session, url, **params):
    params["per_page"] = 100
    while url:
        with session.get(url, params=params, timeout=30) as response:
            response.raise_for_status()
            yield response.json()
            url = response.links.get("next", {}).get("url")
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
    status_path = directory / f"{name}.status.json"
    try:
        operation()
    except (requests.RequestException, ValueError, KeyError) as exc:
        response = getattr(exc, "response", None)
        status = response.status_code if response is not None else None
        if (
            status == 401
            or (status == 403 and response.headers.get("X-RateLimit-Remaining") == "0")
            or status == 429
        ):
            raise
        save_json(
            status_path,
            {
                "status": "unavailable" if status in (403, 404, 410) else "error",
                "http_status": status,
                "error_type": type(exc).__name__,
            },
        )
        print(
            f"{name}: no disponible en {directory} ({status or type(exc).__name__})",
            file=sys.stderr,
        )
    else:
        status_path.unlink(missing_ok=True)


def workflow(session, repo, run, directory):
    # The SHA is a historical lookup, not proof of the exact executed YAML
    # (e.g. pull_request_target or merge refs).
    path = run["path"].split("@", 1)[0]
    sha = run["head_sha"]
    if not path.startswith(".github/workflows/"):
        raise ValueError("Unexpected workflow path")
    url = f"{API}/repos/{repo}/contents/{quote(path, safe='/')}"
    data = get_json(session, url, directory / "workflow.contents.json", ref=sha)
    if data.get("encoding") != "base64":
        raise ValueError("Unsupported content encoding")
    atomic_write(directory / "workflow.yml", base64.b64decode(data["content"]))
    save_json(
        directory / "workflow.lookup.json",
        {"repo": repo, "path": path, "ref": sha, "exact_executed_revision_verified": False},
    )


def annotations(session, repo, job, directory):
    url = job.get("check_run_url", "")
    # Use the check run ID, not an arbitrary URL supplied by metadata.
    match = re.fullmatch(r"https://api\.github\.com/repos/[^/]+/[^/]+/check-runs/(\d+)", url)
    if not match:
        raise ValueError("Missing check run URL")
    url = f"{API}/repos/{repo}/check-runs/{match.group(1)}/annotations"
    all_pages = list(pages(session, url))
    save_json(directory / "annotations.pages.json", all_pages)
    save_json(directory / "annotations.json", [item for page in all_pages for item in page])


def download_log(session, url, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".part")
    try:
        with session.get(url, timeout=(10, 60), stream=True) as response:
            if response.status_code in (404, 410):
                save_json(
                    path.parent / "log.status.json",
                    {"status": "unavailable", "http_status": response.status_code},
                )
                return False
            response.raise_for_status()
            with temporary.open("wb") as file:
                for chunk in response.iter_content(chunk_size=65536):
                    file.write(chunk)
        temporary.replace(path)
        (path.parent / "log.status.json").unlink(missing_ok=True)
        return True
    finally:
        temporary.unlink(missing_ok=True)


def temporal_windows(days, windows, until=None):
    """Return disjoint, inclusive UTC ranges, alternating recent and old."""
    if days <= 0 or windows <= 0 or windows > days:
        raise ValueError("Require 1 <= windows <= days")
    if until is None:
        end = datetime.now(UTC).replace(microsecond=0)
    else:
        # --until is an inclusive UTC calendar date.
        end = datetime.strptime(until, "%Y-%m-%d").replace(tzinfo=UTC)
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


def iter_window_logs(
    repo, destination, session, created, max_per_run, lint=False, flaky=False, workflow_id=None
):
    """Yield each new log, retaining the full metadata for its workflow run."""
    base = f"{API}/repos/{repo}/actions"
    runs_url = (
        f"{base}/workflows/{quote(str(workflow_id), safe='')}/runs"
        if workflow_id is not None
        else f"{base}/runs"
    )
    stats = Counter()
    step_names = Counter()
    lint_reasons = Counter()

    def progress(prefix):
        print(
            f"{prefix} {created} | runs: {stats['runs']} | "
            f"consultados: {stats['inspected']} | jobs fallidos: {stats['failed']} | "
            f"candidatos: {stats['candidates']} | existentes: {stats['existing']} | "
            f"bloqueados por cupo: {stats['capped']} | no disponibles: {stats['unavailable']} | "
            f"runs cambiados: {stats['changed']} | nuevos: {stats['downloaded']}",
            file=sys.stderr,
            flush=True,
        )

    progress("Buscando:")
    # Include successful runs: earlier attempts may have failed.
    for listed in paginate(session, runs_url, "workflow_runs", status="completed", created=created):
        stats["runs"] += 1
        if stats["runs"] % 25 == 0:
            progress("Progreso:")
        # A later GitHub attempt is necessary for the flaky acquisition filter.
        if flaky and not lint and listed["run_attempt"] < 2:
            continue
        stats["inspected"] += 1
        run_id = listed["id"]
        directory = destination / "runs" / str(run_id)
        # Fetch all job pages before selecting logs, including subsequent attempts.
        attempts = []
        for number in range(1, listed["run_attempt"] + 1):
            url = f"{base}/runs/{run_id}/attempts/{number}"
            job_pages = list(pages(session, url + "/jobs"))
            jobs = [job for page in job_pages for job in page["jobs"]]
            attempts.append((number, url, job_pages, jobs))
        failed = [
            (number, job)
            for number, _, _, jobs in attempts
            for job in jobs
            if job["conclusion"] in FAILURE_CONCLUSIONS
        ]
        stats["failed"] += len(failed)
        for _, job in failed:
            steps = failed_steps(job)
            if steps:
                step_names.update(step.get("name") or "(sin nombre)" for step in steps)
            else:
                step_names["(sin step fallido registrado)"] += 1
        if not failed:
            continue
        # Count existing eligible logs (including legacy files) towards the cap.
        # Do not delete or count them as new downloads.
        existing_count = sum(
            (
                directory / "attempts" / str(number) / "failed_jobs" / str(job["id"]) / "log.txt"
            ).exists()
            or (destination / f"{run_id}_{number}_{job['id']}.txt").exists()
            for number, job in failed
        )
        # Apply the filters only after counting ALL existing failed logs.
        # If both flags are supplied, select the union of both candidate sets.
        candidate_modes = {}
        candidate_lint_reasons = {}
        if lint or flaky:
            for number, job in failed:
                modes = []
                reason = lint_reason(job, listed, workflow_id) if lint else None
                if reason:
                    modes.append("lint")
                    candidate_lint_reasons[(number, job["id"])] = reason
                    lint_reasons[reason] += 1
                if flaky and flaky_candidate(number, job, attempts, listed):
                    modes.append("flaky")
                if modes:
                    candidate_modes[(number, job["id"])] = modes
            failed = [
                (number, job) for number, job in failed if (number, job["id"]) in candidate_modes
            ]
            if not failed:
                continue
        if lint:
            # With a per-run cap, prefer direct lint evidence to broad hints.
            priority = {
                "failed_lint_step": 0,
                "lint_job_name": 1,
                "lint_workflow_name": 3,
                "generic_failed_step": 3,
            }
            failed.sort(
                key=lambda pair: min(
                    priority.get(candidate_lint_reasons.get((pair[0], pair[1]["id"])), 4),
                    2 if "flaky" in candidate_modes.get((pair[0], pair[1]["id"]), []) else 4,
                )
            )
        stats["candidates"] += len(failed)
        save_json(directory / "run.listed.json", listed)
        run = get_json(session, f"{base}/runs/{run_id}", directory / "run.json")
        # A rerun may have started while we were enumerating; don't claim a complete snapshot.
        if run["run_attempt"] != listed["run_attempt"] or run["status"] != "completed":
            stats["changed"] += 1
            print(f"Run {run_id} cambió durante la adquisición; se omite.", file=sys.stderr)
            continue
        for number, url, job_pages, jobs in attempts:
            attempt_dir = directory / "attempts" / str(number)
            get_json(session, url, attempt_dir / "attempt.json")
            save_json(attempt_dir / "jobs.pages.json", job_pages)
            save_json(attempt_dir / "jobs.json", {"total_count": len(jobs), "jobs": jobs})
        if not (directory / "workflow.yml").exists():
            optional(
                session, directory, "workflow", lambda: workflow(session, repo, run, directory)
            )
        for number, job in failed:
            job_id = job["id"]
            job_dir = directory / "attempts" / str(number) / "failed_jobs" / str(job_id)
            path = job_dir / "log.txt"
            legacy = destination / f"{run_id}_{number}_{job_id}.txt"
            existing = path.exists() or legacy.exists()
            if existing:
                stats["existing"] += 1
            if existing_count >= max_per_run and not existing:
                stats["capped"] += 1
                continue
            save_json(job_dir / "job.json", job)
            if not (job_dir / "annotations.json").exists():
                optional(
                    session,
                    job_dir,
                    "annotations",
                    lambda: annotations(session, repo, job, job_dir),
                )
            if path.exists():
                continue
            if legacy.exists():
                atomic_write(path, legacy.read_bytes())
                print(f"Log anterior reutilizado: {job_id}")
                continue
            if not download_log(session, f"{base}/jobs/{job_id}/logs", path):
                stats["unavailable"] += 1
                print(f"Log no disponible: {job_id}", file=sys.stderr)
                continue
            existing_count += 1
            if lint or flaky:
                # Preserve sampling provenance separately from GitHub metadata.
                save_json(
                    job_dir / "acquisition.json",
                    {
                        "candidateFilters": candidate_modes[(number, job_id)],
                        "labelVerified": False,
                        **(
                            {"lintCandidateReason": candidate_lint_reasons[(number, job_id)]}
                            if (number, job_id) in candidate_lint_reasons
                            else {}
                        ),
                    },
                )
            stats["downloaded"] += 1
            yield job
    progress("Resumen del intervalo:")
    if lint:
        print("Motivos de selección lint (candidatos, no etiquetas):", file=sys.stderr)
        for reason, count in sorted(lint_reasons.items()):
            print(f"  {count}: {reason}", file=sys.stderr, flush=True)
    if step_names:
        print("Steps fallidos más frecuentes (máximo 10):", file=sys.stderr)
        for name, count in step_names.most_common(10):
            print(f"  {count}: {name}", file=sys.stderr, flush=True)


def download_logs(
    repo,
    n,
    destination,
    session,
    days=90,
    windows=6,
    max_per_run=2,
    until=None,
    lint=False,
    flaky=False,
    workflow_id=None,
):
    """Round-robin across time strata; n still means NEW logs."""
    destination.mkdir(parents=True, exist_ok=True)
    if n <= 0 or max_per_run <= 0:
        raise ValueError("n and max_per_run must be positive")
    ranges = temporal_windows(days, windows, until)
    active = deque(
        (
            created,
            iter_window_logs(
                repo,
                destination,
                session,
                created,
                max_per_run,
                lint=lint,
                flaky=flaky,
                workflow_id=workflow_id,
            ),
        )
        for created in ranges
    )
    counts = dict.fromkeys(ranges, 0)
    downloaded = 0
    try:
        while active and downloaded < n:
            created, iterator = active.popleft()
            try:
                job = next(iterator)
            except StopIteration:
                print(f"Intervalo agotado: {created}", file=sys.stderr)
                continue
            except BaseException:
                iterator.close()
                raise
            active.append((created, iterator))
            downloaded += 1
            counts[created] += 1
            print(f"[{downloaded}/{n}] {job['id']} — {job['name']} ({created})")
    finally:
        for _, iterator in active:
            iterator.close()
        print("Distribución temporal de logs nuevos:")
        for created, count in counts.items():
            print(f"  {created}: {count}")
    return downloaded


def main():
    parser = argparse.ArgumentParser(
        description="Descarga logs fallidos y metadatos P0/P1 de GitHub Actions."
    )
    parser.add_argument("repo", help="Repositorio owner/repo")
    parser.add_argument("n", type=int, help="Número de logs nuevos que descargar")
    parser.add_argument(
        "--days", type=int, default=90, help="Periodo de muestreo en días (por defecto: 90)"
    )
    parser.add_argument(
        "--windows", type=int, default=6, help="Número de intervalos temporales (por defecto: 6)"
    )
    parser.add_argument(
        "--max-per-run",
        type=int,
        default=2,
        help="Máximo de logs seleccionados por run, contando los existentes (por defecto: 2)",
    )
    parser.add_argument(
        "--until", help="Último día del periodo, inclusive, en UTC (YYYY-MM-DD; por defecto: ahora)"
    )
    parser.add_argument(
        "--lint",
        action="store_true",
        help="Buscar candidatos amplios: lint/formato en workflow/job/step o steps fallidos de build/check/validate",
    )
    parser.add_argument(
        "--flaky",
        action="store_true",
        help="Buscar candidatos: step de tests fallido que pasa en un reintento posterior del mismo job y SHA",
    )
    parser.add_argument(
        "--workflow", help="ID numérico o nombre de archivo del workflow, p. ej. ci.yml"
    )
    args = parser.parse_args()
    if args.workflow is not None and not re.fullmatch(
        r"(?:[1-9]\d*|[A-Za-z0-9_.-]+\.ya?ml)", args.workflow
    ):
        parser.error("--workflow debe ser un ID numérico o un nombre de archivo .yml/.yaml")
    if not 1 <= args.windows <= args.days:
        parser.error("Se requiere 1 <= --windows <= --days")
    if args.max_per_run <= 0:
        parser.error("--max-per-run debe ser positivo")
    if args.until is not None:
        try:
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", args.until):
                raise ValueError("Formato inválido")
            datetime.strptime(args.until, "%Y-%m-%d")
        except ValueError:
            parser.error("--until debe ser una fecha válida YYYY-MM-DD")
    if not re.fullmatch(r"[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+", args.repo) or args.repo.split("/")[
        1
    ] in (".", ".."):
        parser.error("El repositorio debe tener formato owner/repo")
    if args.n <= 0:
        parser.error("n debe ser positivo")
    for var in ("GITHUB_TOKEN", "DATASETS_DIR"):
        if not os.environ.get(var):
            parser.error(f"Falta la variable de entorno {var}")
    destination = Path(os.environ["DATASETS_DIR"]).expanduser() / "raw_gh_logs" / args.repo
    try:
        with requests.Session() as session:
            session.headers.update(
                {
                    "Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}",
                    "Accept": "application/vnd.github+json",
                    "X-GitHub-Api-Version": "2022-11-28",
                }
            )
            session.mount(
                "https://",
                HTTPAdapter(
                    max_retries=Retry(
                        total=3,
                        backoff_factor=1,
                        status_forcelist=(500, 502, 503, 504),
                        allowed_methods={"GET"},
                    )
                ),
            )
            count = download_logs(
                args.repo,
                args.n,
                destination,
                session,
                days=args.days,
                windows=args.windows,
                max_per_run=args.max_per_run,
                until=args.until,
                lint=args.lint,
                flaky=args.flaky,
                workflow_id=args.workflow,
            )
    except (requests.RequestException, OSError, ValueError, KeyError) as exc:
        # Avoid printing signed download URLs or credentials.
        response = getattr(exc, "response", None)
        print(
            f"Error: {type(exc).__name__} (HTTP {response.status_code if response is not None else 'n/a'})",
            file=sys.stderr,
        )
        return 1
    print(f"Descargados {count} de {args.n} logs nuevos en {destination}")
    return 0 if count == args.n else 2


if __name__ == "__main__":
    sys.exit(main())
