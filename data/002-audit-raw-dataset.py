#!/usr/bin/env python3
"""Offline audit of raw GitHub Actions logs (before annotation and partitioning). Python >= 3.9."""

import argparse
import hashlib
import json
import math
import os
import random
import re
import statistics
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path


SELECTION_SEED = 42
FAILURES = {"failure", "timed_out"}
ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
TIMESTAMP = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z\s?")
LEGACY = re.compile(r"(\d+)_(\d+)_(\d+)\.txt")
PATTERN_RULES = {
    "github_group": r"##\[(?:group|endgroup)\]",
    "github_error": r"##\[error\]|::error(?:\s|::)",
    "github_warning": r"##\[warning\]|::warning(?:\s|::)",
    "progress": r"\bProgress:\s|\b\d+%\s*[|\[█]|\b(?:resolved|downloaded)\s+\d+.*\b(?:added|reused|downloaded)\s+\d+",
    "dependency_download": r"^\s*(?:Downloading|Downloaded|Fetching|Collecting|Pulling)\s+\S+|\bDownloading\s+https?://",
    "compilation_activity": r"^\s*(?:Compiling|Checking|Building)\s+\S+|\[\d+/\d+\]\s+Building\b",
    "test_pass": r"\btest\s+\S+\s+\.\.\.\s+ok\b|::\S+\s+PASSED\b|^\s*(?:PASS\s+|[✓✔]\s+)",
    "test_failure": r"\btest\s+\S+\s+\.\.\.\s+FAILED\b|::\S+\s+FAILED\b|^\s*(?:FAIL(?:ED)?\s+|[✗✘×]\s+)|\b[1-9]\d*\s+failed\b",
    "stack_trace": r'Traceback \(most recent call last\)|^\s+File "[^"]+", line \d+|^\s+at\s+\S+|^\s*stack backtrace:',
    "warning": r"\bwarn(?:ing)?\b",
    "error": r"\b(?:error|fatal|exception|assertionerror|typeerror|runtimeerror)\b|\b\w+Error:",
    "exit_code": r"\b(?:exit(?:ed)? (?:with )?(?:code|status)|exit code)\s*[:=]?\s*-?\d+",
    "network": r"\b(?:ECONNRESET|ETIMEDOUT|ENOTFOUND|EAI_AGAIN|ECONNREFUSED)\b|\bHTTP\s+[45]\d{2}\b",
    "timeout": r"\b(?:timed out|timeout|time limit exceeded)\b",
    "truncation_marker": r"^\s*(?:##\[warning\]\s*)?(?:\[?output (?:was |has been )?truncated\]?|\[?log(?:s| output)? (?:was |has been )?truncated\]?|maximum log size (?:reached|exceeded))\s*[.!]?\s*$",
}
PATTERNS = {k: re.compile(v, re.I) for k, v in PATTERN_RULES.items()}


def default_output():
    return Path(os.environ["DATASETS_DIR"]).expanduser() / "raw_gh_logs" / "audit"


def read_json(path, expected):
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
        return (obj, "available") if isinstance(obj, expected) else (None, "invalid")
    except FileNotFoundError:
        return None, "missing"
    except (OSError, ValueError, UnicodeError):
        return None, "invalid"


def read_object(path):
    return read_json(path, dict)


def as_int(value):
    return value if type(value) is int else None


def string(value):
    return value if isinstance(value, str) and value.strip() else None


def iso_date(value):
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return value if parsed.tzinfo is not None else None
    except (AttributeError, ValueError):
        return None


def inspect_log(path):
    result = dict(sha256=None, bytes=None, lines=None, patternCounts={}, validationIssues=[])
    issues = result["validationIssues"]
    digest = hashlib.sha256()
    pattern_counts, repeated = Counter(), Counter()
    size = lines = bad_utf8 = binary_controls = 0
    nonblank = False
    try:
        # LF-delimited physical lines; CRLF is one line, final LF creates no extra line.
        with path.open("rb") as f:
            for raw in f:
                digest.update(raw)
                size += len(raw)
                lines += 1
                try:
                    line = raw.decode("utf-8")
                except UnicodeDecodeError:
                    bad_utf8 += 1
                    line = raw.decode("utf-8", errors="replace")
                if "\x00" in line or re.search(r"[\x01-\x06\x0e-\x1a\x1c-\x1f]", line):
                    binary_controls += 1
                # Temporary view for matching only; raw file and SHA remain unchanged.
                if ANSI.search(line):
                    pattern_counts["ansi"] += 1
                clean = ANSI.sub("", line).rstrip("\r\n")
                if TIMESTAMP.match(clean):
                    pattern_counts["timestamp"] += 1
                clean = TIMESTAMP.sub("", clean)
                if not clean.strip():
                    pattern_counts["blank"] += 1
                else:
                    nonblank = True
                    # Fixed-size digests avoid retaining every unique line in memory.
                    repeated[hashlib.sha256(clean.encode("utf-8")).digest()] += 1
                for name, regex in PATTERNS.items():
                    if regex.search(clean):
                        pattern_counts[name] += 1
    except FileNotFoundError:
        issues.append("log_missing")
        return result
    except OSError:
        issues.append("log_unreadable")
        return result
    pattern_counts["repeated_lines"] = sum(n - 1 for n in repeated.values() if n > 1)
    result.update(
        sha256=digest.hexdigest(),
        bytes=size,
        lines=lines,
        patternCounts=dict(sorted(pattern_counts.items())),
    )
    if not nonblank:
        issues.append("log_empty_or_whitespace")
    if bad_utf8:
        issues.append("invalid_utf8")
    if binary_controls:
        issues.append("binary_control_characters")
    if pattern_counts["truncation_marker"]:
        issues.append("possible_truncation_marker")
    if path.with_suffix(".part").exists() or path.with_suffix(path.suffix + ".part").exists():
        issues.append("partial_file_present")
    return result


def jobs_data(path):
    obj, state = read_object(path)
    if state != "available":
        return None, state
    jobs = obj.get("jobs")
    if not isinstance(jobs, list) or not all(isinstance(j, dict) for j in jobs):
        return None, "invalid"
    ids = [as_int(j.get("id")) for j in jobs]
    if None in ids or len(ids) != len(set(ids)) or obj.get("total_count") != len(jobs):
        return jobs, "inconsistent"
    return jobs, "available"


def discover(root):
    """Include existing failed_jobs directories (even absent log) and legacy logs.

    Do NOT treat every failed job in jobs.json as missing: acquisition samples jobs.
    """
    for owner in sorted(root.iterdir()):
        # Reserved for generated reports; never treat it as a repository owner.
        if owner.name in ("audit", "annotations") or not owner.is_dir() or owner.is_symlink():
            continue
        for repo_dir in sorted(owner.iterdir()):
            if not repo_dir.is_dir() or repo_dir.is_symlink():
                continue
            repo = f"{owner.name}/{repo_dir.name}"
            for job_dir in sorted(repo_dir.glob("runs/*/attempts/*/failed_jobs/*")):
                if not job_dir.is_dir():
                    continue
                run_id, attempt, job_id = job_dir.parts[-5], job_dir.parts[-3], job_dir.name
                if not all(x.isdecimal() for x in (run_id, attempt, job_id)):
                    continue
                yield (
                    repo,
                    repo_dir,
                    int(run_id),
                    int(attempt),
                    int(job_id),
                    job_dir / "log.txt",
                    False,
                )
            for path in sorted(repo_dir.glob("*.txt")):
                match = LEGACY.fullmatch(path.name)
                if match and path.is_file():
                    yield repo, repo_dir, *map(int, match.groups()), path, True


def duration_seconds(started_at, completed_at):
    start, end = iso_date(started_at), iso_date(completed_at)
    if start is None or end is None:
        return None
    delta = (
        datetime.fromisoformat(end.replace("Z", "+00:00"))
        - datetime.fromisoformat(start.replace("Z", "+00:00"))
    ).total_seconds()
    return delta if delta >= 0 else None


def step_metadata(job):
    raw = job.get("steps")
    if not isinstance(raw, list) or not all(isinstance(item, dict) for item in raw):
        return None
    return [
        dict(
            number=as_int(item.get("number")),
            name=string(item.get("name")),
            status=string(item.get("status")),
            conclusion=string(item.get("conclusion")),
            startedAt=iso_date(item.get("started_at")),
            completedAt=iso_date(item.get("completed_at")),
            durationSeconds=duration_seconds(item.get("started_at"), item.get("completed_at")),
        )
        for item in raw
    ]


def execution_observed(job):
    """Evidence of execution beyond standard runner setup/cleanup, not proof of main task completion."""
    if job.get("conclusion") == "skipped":
        return False
    steps = step_metadata(job)
    if steps is None:
        return None
    administrative = {
        "set up job",
        "complete job",
        "set up runner",
        "initialize containers",
        "stop containers",
    }
    substantive = [
        s
        for s in steps
        if s["name"]
        and s["name"].strip().lower() not in administrative
        and not s["name"].strip().lower().startswith("post ")
    ]
    for step in substantive:
        if (
            step["startedAt"]
            and step["status"] in ("completed", "in_progress")
            and (
                step["conclusion"] in ("success", "failure", "timed_out", "neutral")
                or (step["status"] == "in_progress" and step["conclusion"] is None)
            )
        ):
            return True
    if (
        substantive
        and all(s["name"] for s in steps)
        and all(s["conclusion"] == "skipped" for s in substantive)
    ):
        return False
    # No positive evidence is not proof of no execution (especially cancelled or missing steps).
    return None


TERMINAL_CONCLUSIONS = {
    "success",
    "failure",
    "timed_out",
    "cancelled",
    "skipped",
    "neutral",
    "action_required",
    "stale",
    "startup_failure",
}


def explicit_sha(value):
    # GitHub Actions head_sha is a full 40-character commit SHA, not a placeholder.
    return (
        value.lower()
        if isinstance(value, str) and re.fullmatch(r"[0-9a-fA-F]{40}", value)
        else None
    )


def retry_history(run_dir, run, attempt, job, job_id):
    total = as_int(run.get("run_attempt"))
    directories = {
        int(p.name): p
        for p in (run_dir / "attempts").glob("*")
        if p.is_dir() and p.name.isdecimal()
    }
    expected = set(range(1, total + 1)) if total is not None and 0 < total <= 10000 else set()
    available, incomplete, matches, ambiguous = [], [], [], []
    name, current_sha = string(job.get("name")), explicit_sha(job.get("head_sha"))
    current, state = jobs_data(run_dir / "attempts" / str(attempt) / "jobs.json")
    current_named = [j for j in (current or []) if name and j.get("name") == name]
    # Require explicit SHA in both current job records and the matched job. Never infer it from run.json.
    unique_current = (
        state == "available"
        and bool(current_sha)
        and len(current_named) == 1
        and current_named[0].get("id") == job_id
        and explicit_sha(current_named[0].get("head_sha")) == current_sha
        and (
            not explicit_sha(run.get("head_sha"))
            or explicit_sha(run.get("head_sha")) == current_sha
        )
    )
    known_run_id = as_int(run.get("id")) or as_int(job.get("run_id"))
    if unique_current and (
        (
            known_run_id is not None
            and any(j.get("run_id") not in (None, known_run_id) for j in (job, current_named[0]))
        )
        or any(j.get("run_attempt") not in (None, attempt) for j in (job, current_named[0]))
        or job.get("id") not in (None, job_id)
    ):
        unique_current = False
    reasons = {}
    for number, directory in sorted(directories.items()):
        jobs, state = jobs_data(directory / "jobs.json")
        if state != "available":
            incomplete.append(number)
            continue
        available.append(number)
        if number == attempt or not name:
            continue
        same_name = [j for j in jobs if j.get("name") == name]
        if not same_name:
            continue
        if not unique_current or len(same_name) != 1:
            ambiguous.append(number)
            reasons[str(number)] = (
                ("missing_head_sha" if not current_sha else "current_identity_unverified")
                if not unique_current
                else "duplicate_job_name"
            )
            continue
        other = same_name[0]
        other_sha = explicit_sha(other.get("head_sha"))
        if not other_sha or other_sha != current_sha:
            ambiguous.append(number)
            reasons[str(number)] = "missing_head_sha" if not other_sha else "different_head_sha"
            continue
        if (
            known_run_id is not None
            and other.get("run_id") is not None
            and other["run_id"] != known_run_id
        ) or (other.get("run_attempt") is not None and other["run_attempt"] != number):
            ambiguous.append(number)
            reasons[str(number)] = "contradictory_job_identity"
            continue
        matches.append(
            dict(
                runAttempt=number,
                jobId=other["id"],
                headSha=other_sha,
                sameHeadSha=True,
                status=string(other.get("status")),
                conclusion=string(other.get("conclusion")),
                startedAt=iso_date(other.get("started_at")),
                completedAt=iso_date(other.get("completed_at")),
                durationSeconds=duration_seconds(
                    other.get("started_at"), other.get("completed_at")
                ),
                executionObserved=execution_observed(other),
            )
        )
    missing = sorted(expected - set(available))
    complete = (
        bool(expected) and not missing and not incomplete and not (set(directories) - expected)
    )
    later = [m for m in matches if m["runAttempt"] > attempt]
    later_known = (
        unique_current
        and bool(expected)
        and attempt in expected
        and not (set(directories) - expected)
        and all(n in available and n not in ambiguous for n in expected if n > attempt)
    )
    # Three separate observations: corresponding job entry, execution evidence, successful execution.
    appeared = True if later else (False if later_known else None)
    retried = (
        True
        if any(m["executionObserved"] is True for m in later)
        else False
        if later_known and all(m["executionObserved"] is False for m in later)
        else None
    )

    def known_not_passed(m):
        return m["executionObserved"] is False or (
            m["status"] == "completed" and m["conclusion"] in TERMINAL_CONCLUSIONS - {"success"}
        )

    passed = (
        True
        if any(
            m["executionObserved"] is True
            and m["status"] == "completed"
            and m["conclusion"] == "success"
            for m in later
        )
        else False
        if later_known and all(known_not_passed(m) for m in later)
        else None
    )
    return dict(
        totalRunAttempts=total,
        availableAttempts=available,
        missingOrInvalidAttempts=sorted(set(missing + incomplete)),
        historyComplete=complete,
        matchingMethod="unique_exact_job_name_same_run_explicit_equal_head_sha",
        currentIdentityVerified=bool(unique_current),
        matchingJobs=matches,
        ambiguousAttempts=ambiguous,
        ambiguityReasons=reasons,
        matchingJobAppearedLater=appeared,
        matchingJobRetried=retried,
        matchingJobPassedLater=passed,
    )


def check_annotations(path):
    raw, state = read_json(path, list)
    if state != "available":
        return None, None, state
    if not all(isinstance(item, dict) for item in raw):
        return None, None, "invalid"
    records = [
        dict(
            path=string(item.get("path")),
            startLine=as_int(item.get("start_line")),
            endLine=as_int(item.get("end_line")),
            startColumn=as_int(item.get("start_column")),
            endColumn=as_int(item.get("end_column")),
            level=string(item.get("annotation_level")),
            title=string(item.get("title")),
            message=string(item.get("message")),
            rawDetails=string(item.get("raw_details")),
        )
        for item in raw
    ]
    counts = dict(notice=0, warning=0, failure=0, other=0)
    for item in records:
        level = item["level"]
        counts[level if level in ("notice", "warning", "failure") else "other"] += 1
    return records, counts, state


def workflow_digest(path):
    try:
        digest = hashlib.sha256()
        size = 0
        with path.open("rb") as f:
            for block in iter(lambda: f.read(65536), b""):
                digest.update(block)
                size += len(block)
        return (digest.hexdigest(), "available") if size else (None, "invalid")
    except FileNotFoundError:
        return None, "missing"
    except OSError:
        return None, "invalid"


def runner_labels(job):
    labels = job.get("labels")
    return labels if isinstance(labels, list) and all(isinstance(x, str) for x in labels) else None


def audit_sample(entry, datasets):
    repo, repo_dir, run_id, attempt, job_id, path, legacy = entry
    run_dir = repo_dir / "runs" / str(run_id)
    attempt_dir = run_dir / "attempts" / str(attempt)
    job_dir = attempt_dir / "failed_jobs" / str(job_id)
    run, run_state = read_object(run_dir / "run.json")
    att, att_state = read_object(attempt_dir / "attempt.json")
    job, job_state = read_object(job_dir / "job.json")
    jobs, jobs_state = jobs_data(attempt_dir / "jobs.json")
    annotations, annotation_counts, annotations_state = check_annotations(
        job_dir / "annotations.json"
    )
    workflow_sha, workflow_state = workflow_digest(run_dir / "workflow.yml")
    states = dict(
        run=run_state,
        attempt=att_state,
        job=job_state,
        jobs=jobs_state,
        workflow=workflow_state,
        annotations=annotations_state,
    )
    run, att, job = run or {}, att or {}, job or {}
    log = inspect_log(path)
    issues = log["validationIssues"]
    for key in ("run", "attempt", "job", "jobs"):
        if states[key] != "available":
            issues.append(f"metadata_{key}_{states[key]}")
    if not job and jobs:
        job = next((j for j in jobs if j.get("id") == job_id), {})
    for value, expected, key in [
        (run.get("id"), run_id, "run_id"),
        (att.get("id"), run_id, "attempt_run_id"),
        (att.get("run_attempt"), attempt, "attempt_number"),
        (job.get("id"), job_id, "job_id"),
        (job.get("run_id"), run_id, "job_run_id"),
        (job.get("run_attempt"), attempt, "job_attempt"),
    ]:
        if value is not None and value != expected:
            issues.append(f"mismatch_{key}")
    if jobs_state == "available" and not any(j.get("id") == job_id for j in jobs):
        issues.append("job_not_in_attempt_jobs")
    sha = string(run.get("head_sha")) or string(job.get("head_sha"))
    if sha and any(
        v and v != sha for v in (string(job.get("head_sha")), string(att.get("head_sha")))
    ):
        issues.append("mismatch_head_sha")
    created = iso_date(run.get("created_at"))
    if not created:
        issues.append("missing_or_invalid_run_created_at")
    name = string(job.get("name"))
    conclusion = string(job.get("conclusion"))
    if not sha or not name:
        issues.append("missing_head_sha_or_job_name")
    if not (string(run.get("name")) or string(job.get("workflow_name"))):
        issues.append("missing_workflow_name")
    if conclusion not in FAILURES:
        issues.append("unexpected_or_missing_job_conclusion")
    history = retry_history(run_dir, run, attempt, job, job_id)
    if not history["historyComplete"]:
        issues.append("attempt_history_incomplete")
    fatal = {
        "log_missing",
        "log_unreadable",
        "log_empty_or_whitespace",
        "invalid_utf8",
        "binary_control_characters",
    }
    status = "invalid" if fatal.intersection(issues) else ("suspect" if issues else "valid")
    steps = step_metadata(job)
    check_url = string(job.get("check_run_url")) or ""
    check_match = re.fullmatch(
        r"https://api\.github\.com/repos/[^/]+/[^/]+/check-runs/(\d+)", check_url
    )
    lookup, _ = read_object(run_dir / "workflow.lookup.json")
    workflow_lookup = (
        dict(
            path=string(lookup.get("path")),
            ref=string(lookup.get("ref")),
            exactExecutedRevisionVerified=lookup.get("exact_executed_revision_verified")
            if isinstance(lookup.get("exact_executed_revision_verified"), bool)
            else None,
        )
        if lookup is not None
        else None
    )
    return dict(
        id=f"{repo}:{run_id}:{attempt}:{job_id}" + (":legacy" if legacy else ""),
        repo=repo,
        ciProvider="github-actions",
        workflowName=string(run.get("name")) or string(job.get("workflow_name")),
        workflowId=as_int(run.get("workflow_id")),
        workflowPath=string(run.get("path")),
        event=string(run.get("event")),
        headBranch=string(run.get("head_branch")),
        runConclusion=string(run.get("conclusion")),
        attemptConclusion=string(att.get("conclusion")),
        runId=run_id,
        runAttempt=attempt,
        jobId=job_id,
        jobName=name,
        headSha=sha,
        conclusion=conclusion,
        createdAt=created,
        collectedAt=None,
        runnerLabels=runner_labels(job),
        runnerName=string(job.get("runner_name")),
        runnerGroupName=string(job.get("runner_group_name")),
        jobStatus=string(job.get("status")),
        jobStartedAt=iso_date(job.get("started_at")),
        jobCompletedAt=iso_date(job.get("completed_at")),
        jobDurationSeconds=duration_seconds(job.get("started_at"), job.get("completed_at")),
        steps=steps,
        failedSteps=None
        if steps is None
        else [
            step["number"]
            for step in steps
            if step["conclusion"] in FAILURES and step["number"] is not None
        ],
        checkRunId=int(check_match.group(1)) if check_match else None,
        checkAnnotations=annotations,
        checkAnnotationCounts=annotation_counts,
        workflowSha256=workflow_sha,
        workflowLookup=workflow_lookup,
        rawPath=path.relative_to(datasets).as_posix(),
        **log,
        validationStatus=status,
        metadataAvailable={k: v == "available" for k, v in states.items()},
        metadataStatus=states,
        retryHistory=history,
        relatedGroupId=f"{repo}:{run_id}",
        exactDuplicateGroupId=None,
        storageLayout="legacy" if legacy else "hierarchical",
    )


def teacher_metadata(row):
    """Compact projection, no labels, no log, no synthetic previousAttempts."""
    # Raw annotations remain complete in the manifest; teacher gets bounded diagnostic messages.
    raw = row["checkAnnotations"]
    selected = None
    omitted = None
    truncated = None
    if raw is not None:
        relevant = [a for a in raw if a["level"] in ("failure", "warning")]
        relevant.sort(key=lambda a: a["level"] != "failure")  # stable within severity
        selected = []
        truncated = 0
        remaining_chars = 12000
        for annotation in relevant[:20]:
            compact = {
                key: annotation[key]
                for key in (
                    "path",
                    "startLine",
                    "endLine",
                    "level",
                    "title",
                    "message",
                    "rawDetails",
                )
            }
            # Bound all string fields, including unusually long source paths and titles.
            changed = False
            for key, limit in (
                ("path", 500),
                ("title", 500),
                ("message", 2000),
                ("rawDetails", 1000),
            ):
                value = compact[key]
                if value is not None and len(value) > limit:
                    compact[key] = value[:limit]
                    changed = True
            size = len(json.dumps(compact, ensure_ascii=False))
            if size > remaining_chars:
                break
            remaining_chars -= size
            truncated += int(changed)
            selected.append(compact)
        omitted = len(raw) - len(selected)
    steps = row["steps"]
    history = row["retryHistory"]
    context = {
        k: row[k]
        for k in (
            "repo",
            "ciProvider",
            "headSha",
            "jobName",
            "workflowName",
            "event",
            "runAttempt",
            "conclusion",
            "attemptConclusion",
            "runnerLabels",
            "runnerGroupName",
            "jobDurationSeconds",
        )
    }
    context["steps"] = (
        None
        if steps is None
        else [
            {k: step[k] for k in ("number", "name", "status", "conclusion", "durationSeconds")}
            for step in steps
        ]
    )
    context["failedSteps"] = row["failedSteps"]
    context["githubRetryHistory"] = {
        "historyComplete": history["historyComplete"],
        "currentIdentityVerified": history["currentIdentityVerified"],
        "matchingJobAppearedLater": history["matchingJobAppearedLater"],
        "matchingJobRetried": history["matchingJobRetried"],
        "matchingJobPassedLater": history["matchingJobPassedLater"],
        "ambiguousAttempts": history["ambiguousAttempts"],
        "matchingJobs": [
            {
                **{
                    k: match[k]
                    for k in (
                        "runAttempt",
                        "sameHeadSha",
                        "status",
                        "conclusion",
                        "executionObserved",
                        "durationSeconds",
                    )
                },
                "relativeToCurrentAttempt": "later"
                if match["runAttempt"] > row["runAttempt"]
                else "earlier",
            }
            for match in history["matchingJobs"]
        ],
    }
    context["checkAnnotations"] = selected
    context["checkAnnotationCoverage"] = {
        "total": None if raw is None else len(raw),
        "omitted": omitted,
        "truncatedRecords": truncated,
    }
    context["logIntegrity"] = {
        "possibleTruncation": "possible_truncation_marker" in row["validationIssues"],
        "validationStatus": row["validationStatus"],
        "validationIssues": row["validationIssues"],
    }
    # A final run conclusion can describe a later attempt; intentionally omit it here.
    return {"sampleId": row["id"], "metadata": context}


def distribution(values):
    values = sorted(v for v in values if v is not None)
    if not values:
        return dict(
            count=0, min=None, median=None, p75=None, p90=None, p95=None, p99=None, max=None
        )
    return dict(
        count=len(values),
        min=values[0],
        median=statistics.median(values),
        **{f"p{p}": values[math.ceil(p / 100 * len(values)) - 1] for p in (75, 90, 95, 99)},
        max=values[-1],
    )


def status_counts(rows):
    return {
        s: sum(r["validationStatus"] == s for r in rows) for s in ("valid", "suspect", "invalid")
    }


def summarize(rows):
    return dict(
        total=len(rows),
        **status_counts(rows),
        distinctValidJobIdentities=len(
            {
                (r["repo"], r["runId"], r["runAttempt"], r["jobId"])
                for r in rows
                if r["validationStatus"] == "valid"
            }
        ),
        readableLogCount=sum(r["sha256"] is not None for r in rows),
        bytes=distribution(r["bytes"] for r in rows),
        lines=distribution(r["lines"] for r in rows),
        validBytes=distribution(r["bytes"] for r in rows if r["validationStatus"] == "valid"),
        validLines=distribution(r["lines"] for r in rows if r["validationStatus"] == "valid"),
    )


def frequency(rows, field, names):
    return {
        k: {
            "logs": sum(r[field].get(k, 0) > 0 for r in rows),
            "lines": sum(r[field].get(k, 0) for r in rows),
        }
        for k in sorted(names)
    }


def grouped(rows, key):
    groups = defaultdict(list)
    for r in rows:
        value = key(r)
        if value is not None:
            groups[value].append(r)
    return groups


def select_one_per_run(rows, seed=SELECTION_SEED):
    """Select at most one readable failed job per (repo, runId), across all attempts.

    Prefer valid samples, then eligible suspect samples. Sample uniformly among
    distinct eligible job identities, not physical files. Prefer hierarchical
    storage over legacy for copies of the same identity at equal validity.
    No log content, labels or retry outcome is used to rank eligible jobs.
    """

    def eligible(row):
        return (
            row["validationStatus"] in ("valid", "suspect")
            and row["sha256"] is not None
            and row["conclusion"] in FAILURES
            and not any(
                issue.startswith("mismatch_") or issue == "job_not_in_attempt_jobs"
                for issue in row["validationIssues"]
            )
        )

    groups = grouped(rows, lambda r: (r["repo"], r["runId"]))
    selected, decisions = [], []
    for (repo, run_id), members in sorted(groups.items()):
        candidates = [r for r in members if eligible(r)]
        valid = [r for r in candidates if r["validationStatus"] == "valid"]
        pool = valid or candidates
        identities = grouped(pool, lambda r: (r["runAttempt"], r["jobId"]))
        representatives = [
            min(copies, key=lambda r: (r["storageLayout"] != "hierarchical", r["id"], r["rawPath"]))
            for _, copies in sorted(identities.items())
        ]
        # Independent seed per run: stable if input order changes or other runs are added.
        run_seed = hashlib.sha256(
            json.dumps([seed, repo, run_id], ensure_ascii=False, separators=(",", ":")).encode(
                "utf-8"
            )
        ).digest()
        chosen = random.Random(run_seed).choice(representatives) if representatives else None
        if chosen is not None:
            selected.append(chosen)
        representative_ids = {id(r) for r in representatives}
        decisions.append(
            dict(
                repo=repo,
                runId=run_id,
                selectedSampleId=chosen["id"] if chosen else None,
                eligibleJobIdentities=len(identities),
                candidateCount=len(members),
                excluded=[
                    dict(
                        sampleId=r["id"],
                        rawPath=r["rawPath"],
                        validationStatus=r["validationStatus"],
                        validationIssues=r["validationIssues"],
                        reason=(
                            "ineligible"
                            if not eligible(r)
                            else "lower_validation_priority"
                            if valid and r["validationStatus"] != "valid"
                            else "duplicate_storage"
                            if id(r) not in representative_ids
                            else "other_job_in_run"
                        ),
                    )
                    for r in sorted(members, key=lambda r: (r["id"], r["rawPath"]))
                    if r is not chosen
                ],
            )
        )
    selected.sort(key=lambda r: r["id"])
    if len({(r["repo"], r["runId"]) for r in selected}) != len(selected):
        raise ValueError("Run selection produced duplicate runs")
    by_repo = {}
    for repo, members in sorted(grouped(rows, lambda r: r["repo"]).items()):
        kept = [r for r in selected if r["repo"] == repo]
        by_repo[repo] = dict(
            discoveredSamples=len(members),
            discoveredRuns=len({r["runId"] for r in members}),
            selectedSamples=len(kept),
            selectedValid=sum(r["validationStatus"] == "valid" for r in kept),
            excludedSamples=len(members) - len(kept),
        )
    return selected, dict(
        policy="one_job_per_repository_run",
        seed=seed,
        discoveredSamples=len(rows),
        discoveredRuns=len(groups),
        discoveredValidationStatus=status_counts(rows),
        selectedSamples=len(selected),
        excludedSamples=len(rows) - len(selected),
        runsWithoutEligibleLog=len(groups) - len(selected),
        byRepository=by_repo,
        runs=decisions,
    )


def execution_statistics(rows):
    def scalar(field):
        counts = Counter(r[field] if r[field] is not None else "(desconocido)" for r in rows)
        return dict(sorted(counts.items()))

    def by_repo_name(field):
        groups = grouped(rows, lambda r: (r["repo"], r[field] or "(desconocido)"))
        return [
            dict(repo=repo, name=name, **status_counts(members), total=len(members))
            for (repo, name), members in sorted(groups.items())
        ]

    labels, failed_steps = Counter(), Counter()
    annotation_totals = Counter({"notice": 0, "warning": 0, "failure": 0, "other": 0})
    for row in rows:
        labels.update(
            set(row["runnerLabels"])
            if row["runnerLabels"]
            else ["(sin etiquetas)" if row["runnerLabels"] == [] else "(desconocido)"]
        )
        steps = row["steps"]
        if steps is None:
            failed_steps["(steps desconocidos)"] += 1
        else:
            names = {s["name"] or "(sin nombre)" for s in steps if s["conclusion"] in FAILURES}
            failed_steps.update(names or {"(sin step fallido registrado)"})
        if row["checkAnnotationCounts"] is not None:
            annotation_totals.update(row["checkAnnotationCounts"])

    def annotation_stats(members):
        known = [r for r in members if r["checkAnnotations"] is not None]
        return dict(
            available=len(known),
            missingOrInvalid=len(members) - len(known),
            withAnnotations=sum(bool(r["checkAnnotations"]) for r in known),
            withFailureAnnotations=sum(r["checkAnnotationCounts"]["failure"] > 0 for r in known),
            annotationsPerSample=distribution(len(r["checkAnnotations"]) for r in known),
        )

    return dict(
        byWorkflow=by_repo_name("workflowName"),
        byJobName=by_repo_name("jobName"),
        byEvent=scalar("event"),
        byConclusion=scalar("conclusion"),
        byRunConclusion=scalar("runConclusion"),
        byAttemptConclusion=scalar("attemptConclusion"),
        byRunnerLabel=dict(sorted(labels.items())),
        byRunnerGroup=scalar("runnerGroupName"),
        byFailedStep=dict(sorted(failed_steps.items())),
        durations=dict(
            jobSeconds=distribution(r["jobDurationSeconds"] for r in rows),
            stepSeconds=distribution(
                s["durationSeconds"] for r in rows for s in (r["steps"] or [])
            ),
            failedStepSeconds=distribution(
                s["durationSeconds"]
                for r in rows
                for s in (r["steps"] or [])
                if s["conclusion"] in FAILURES
            ),
        ),
        stepCoverage=dict(
            available=sum(r["steps"] is not None for r in rows),
            withFailedSteps=sum(
                any(s["conclusion"] in FAILURES for s in (r["steps"] or [])) for r in rows
            ),
        ),
        checkAnnotations=dict(
            **annotation_stats(rows),
            byLevel=dict(annotation_totals),
            byRepository={
                repo: annotation_stats(members)
                for repo, members in sorted(grouped(rows, lambda r: r["repo"]).items())
            },
        ),
        workflowCoverage=dict(
            withHash=sum(r["workflowSha256"] is not None for r in rows),
            distinctHashes=len(
                {r["workflowSha256"] for r in rows if r["workflowSha256"] is not None}
            ),
        ),
    )


def make_report(rows):
    hashes = grouped(rows, lambda r: r["sha256"])
    duplicates = []
    for sha, members in sorted(hashes.items()):
        if len(members) > 1:
            for r in members:
                r["exactDuplicateGroupId"] = sha
            duplicates.append(
                dict(sha256=sha, count=len(members), sampleIds=[r["id"] for r in members])
            )
    # Separate same job stored twice from separate jobs of a matrix/run.
    jobs = grouped(rows, lambda r: (r["repo"], r["runId"], r["runAttempt"], r["jobId"]))
    runs = grouped(rows, lambda r: r["relatedGroupId"])
    commits = grouped(rows, lambda r: (r["repo"], r["headSha"]) if r["headSha"] else None)
    same_attempt = grouped(rows, lambda r: (r["repo"], r["runId"], r["runAttempt"]))

    def related(groups):
        result = []
        for key, members in sorted(groups.items()):
            distinct = {(r["runId"], r["runAttempt"], r["jobId"]) for r in members}
            if len(distinct) > 1:
                result.append(
                    {
                        "key": key,
                        "distinctJobs": len(distinct),
                        "sampleIds": [r["id"] for r in members],
                    }
                )
        return result

    by_repo = {k: summarize(v) for k, v in sorted(grouped(rows, lambda r: r["repo"]).items())}
    observed = [r for r in rows if r["sha256"] is not None and r["validationStatus"] != "invalid"]
    dates = sorted(r["createdAt"] for r in rows if r["createdAt"])
    return dict(
        schemaVersion=2,
        summary=summarize(rows),
        distinctJobIdentities=len(jobs),
        byRepository=by_repo,
        **execution_statistics(rows),
        validationIssues=dict(
            sorted(Counter(i for r in rows for i in r["validationIssues"]).items())
        ),
        exactDuplicates=duplicates,
        exactDuplicateExcess=sum(g["count"] - 1 for g in duplicates),
        duplicateJobIdentities=[
            {"key": k, "sampleIds": [r["id"] for r in v]}
            for k, v in sorted(jobs.items())
            if len(v) > 1
        ],
        relatedRunGroups=related(runs),
        relatedCommitGroups=related(commits),
        relatedSameAttemptGroups=related(same_attempt),
        metadataAvailability={
            k: dict(sorted(Counter(r["metadataStatus"][k] for r in rows).items()))
            for k in ("run", "attempt", "job", "jobs", "workflow", "annotations")
        },
        retryHistory={
            "completeLogs": sum(r["retryHistory"]["historyComplete"] for r in rows),
            "multipleAttemptsLogs": sum(
                (r["retryHistory"]["totalRunAttempts"] or 0) > 1 for r in rows
            ),
            "matchingJobAppearedLater": tri_counts(rows, "matchingJobAppearedLater"),
            "matchingJobRetried": tri_counts(rows, "matchingJobRetried"),
            "matchingJobPassedLater": tri_counts(rows, "matchingJobPassedLater"),
        },
        temporalCoverage={
            "firstRunCreatedAt": dates[0] if dates else None,
            "lastRunCreatedAt": dates[-1] if dates else None,
            "logsByMonth": dict(sorted(Counter(d[:7] for d in dates).items())),
        },
        frequencyScope="valid and suspect logs; count matching lines, not regex occurrences; overlapping categories",
        frequencySampleCount=len(observed),
        outputPatterns=frequency(
            observed,
            "patternCounts",
            set(PATTERNS) | {"timestamp", "ansi", "blank", "repeated_lines"},
        ),
        limitations=[
            "No se detectan herramientas ni ecosistemas; los patrones de salida son heurísticos y no son etiquetas de causa.",
            "Missing logs are detected during discovery and audit; excluded samples are recorded in runSelection, not counted in the selected summary.",
            "Valid means local checks passed, not proof of complete original CI output.",
            "Related jobs may have different causes; matrix structure and root cause are not inferred.",
            "Matching requires unique exact job name and explicit equal SHA in the same run; it is still a heuristic, not proof of flaky behavior.",
            "Execution requires a started non-administrative step with completed/in-progress status and execution outcome or in-progress status; it does not prove that the main task ran. Missing evidence is unknown.",
            "A later successful execution is retrospective and not a previous ci-triage decision.",
            "Check annotation coordinates refer to source files; availability at decision time is not verified.",
            "Workflow hash identifies the stored YAML bytes, not necessarily the exact executed revision.",
            "No se calculan tokens; no se modifica ni normaliza el log original.",
            "createdAt is run.created_at, not acquisition time; collectedAt is null.",
            "Sizes include all readable files; valid-only distributions also provided. P75/P90/P95/P99 use nearest rank.",
            "Repeated lines count excess identical nonblank lines after removing timestamps and ANSI for counting only.",
            "Legacy files are retained; physical copies do not increase the probability of selecting a job.",
        ],
    )


def tri_counts(rows, key):
    return {
        label: sum(r["retryHistory"][key] is value for r in rows)
        for label, value in [("yes", True), ("no", False), ("unknown", None)]
    }


def md_cell(value):
    return str(value).replace("|", r"\|").replace("\r", " ").replace("\n", " ")


def execution_markdown(report):
    out = [
        "",
        "## Distribución de ejecuciones",
        "",
        "Los recuentos se refieren a las muestras seleccionadas para el manifiesto; no representan todos los jobs de GitHub. Las etiquetas de runner y los steps fallidos pueden solaparse.",
    ]
    for title, key in [
        ("Workflows por repositorio", "byWorkflow"),
        ("Jobs por repositorio", "byJobName"),
    ]:
        out += [
            "",
            f"### {title}",
            "",
            "| Repositorio | Nombre | Total | valid | suspect | invalid |",
            "|---|---|---:|---:|---:|---:|",
        ]
        for row in sorted(report[key], key=lambda r: (-r["total"], r["repo"], r["name"])):
            out.append(
                "| "
                + " | ".join(
                    md_cell(row[k])
                    for k in ("repo", "name", "total", "valid", "suspect", "invalid")
                )
                + " |"
            )
    for title, key in [
        ("Eventos", "byEvent"),
        ("Conclusión del job", "byConclusion"),
        ("Última conclusión del run", "byRunConclusion"),
        ("Conclusión del intento", "byAttemptConclusion"),
        ("Etiquetas del runner", "byRunnerLabel"),
        ("Grupos de runners", "byRunnerGroup"),
        ("Steps fallidos por nombre", "byFailedStep"),
    ]:
        out += ["", f"### {title}", "", "| Valor | Muestras |", "|---|---:|"]
        out += [
            f"| {md_cell(k)} | {v} |"
            for k, v in sorted(report[key].items(), key=lambda p: (-p[1], p[0]))
        ] or ["| Sin datos | 0 |"]
    out += [
        "",
        "## Duraciones (segundos)",
        "",
        "| Métrica | N | Mínimo | Mediana | p75 | p90 | p95 | p99 | Máximo |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for title, key in [
        ("Jobs", "jobSeconds"),
        ("Steps", "stepSeconds"),
        ("Steps fallidos", "failedStepSeconds"),
    ]:
        d = report["durations"][key]
        out.append(
            "| "
            + title
            + " | "
            + " | ".join(
                str(d[k]) if d[k] is not None else "—"
                for k in ("count", "min", "median", "p75", "p90", "p95", "p99", "max")
            )
            + " |"
        )
    steps, ann, wf = report["stepCoverage"], report["checkAnnotations"], report["workflowCoverage"]
    out += [
        "",
        f"Muestras con steps disponibles: {steps['available']}; con algún step fallido: {steps['withFailedSteps']}.",
        f"Muestras con hash del workflow: {wf['withHash']}; hashes distintos: {wf['distinctHashes']}.",
        "",
        "## Check annotations",
        "",
        f"Disponibles: {ann['available']}; ausentes o inválidas: {ann['missingOrInvalid']}; con alguna anotación: {ann['withAnnotations']}; con alguna de nivel failure: {ann['withFailureAnnotations']}.",
        "",
        "| Nivel | Anotaciones |",
        "|---|---:|",
    ]
    out += [f"| {k} | {v} |" for k, v in ann["byLevel"].items()]
    out += [
        "",
        "| Repositorio | Disponibles | Ausentes/ inválidas | Con anotaciones | Con failure |",
        "|---|---:|---:|---:|---:|",
    ]
    for repo, a in ann["byRepository"].items():
        out.append(
            f"| {md_cell(repo)} | {a['available']} | {a['missingOrInvalid']} | {a['withAnnotations']} | {a['withFailureAnnotations']} |"
        )
    d = ann["annotationsPerSample"]
    out += [
        "",
        "Distribución del número de anotaciones por muestra con recurso disponible (incluye listas vacías): "
        + ", ".join(f"{k}={v if v is not None else '—'}" for k, v in d.items())
        + ".",
    ]
    return out


def field_dictionary():
    """Document every extracted field and the smaller teacher projection."""
    sections = [
        (
            "Identificación y procedencia",
            {
                "id": "Identificador de muestra: repo:runId:runAttempt:jobId; sufijo :legacy para copias antiguas.",
                "repo": "Repositorio owner/name.",
                "ciProvider": "Proveedor de CI (github-actions).",
                "runId": "Identificador del workflow run.",
                "runAttempt": "Número de intento.",
                "jobId": "Identificador del job.",
                "jobName": "Nombre del job.",
                "headSha": "SHA del run, o del job si no consta el del run; las contradicciones se registran.",
                "createdAt": "Fecha de creación del run, no del job.",
                "collectedAt": "Fecha de adquisición desconocida (null).",
                "rawPath": "Ruta del log relativa a DATASETS_DIR.",
                "storageLayout": "hierarchical o legacy.",
            },
        ),
        (
            "Workflow y evento",
            {
                "workflowName": "Nombre del workflow.",
                "workflowId": "ID del workflow según run.json.",
                "workflowPath": "Ruta/referencia del workflow indicada por GitHub.",
                "event": "Evento que desencadenó el run.",
                "headBranch": "Rama indicada por el run.",
                "runConclusion": "Última conclusión del run almacenada; puede corresponder a un intento posterior.",
                "attemptConclusion": "Conclusión del intento del job; puede incluir información posterior a su finalización.",
                "workflowSha256": "SHA-256 de los bytes del workflow.yml local no vacío; no prueba que sea el ejecutado.",
                "workflowLookup": "Procedencia del YAML histórico; null si no está disponible.",
                "workflowLookup.path": "Ruta consultada.",
                "workflowLookup.ref": "Referencia de la consulta.",
                "workflowLookup.exactExecutedRevisionVerified": "Si el descargador verificó la revisión ejecutada; null si no consta.",
            },
        ),
        (
            "Job, runner y steps",
            {
                "conclusion": "Resultado del job seleccionado.",
                "jobStatus": "Estado del job.",
                "runnerLabels": "Etiquetas declaradas del runner; no garantizan hardware ni versión de SO.",
                "runnerName": "Nombre del runner.",
                "runnerGroupName": "Grupo del runner.",
                "jobStartedAt / jobCompletedAt": "Timestamps del job con zona horaria, si son válidos.",
                "jobDurationSeconds": "Diferencia no negativa entre fin e inicio, en segundos.",
                "steps": "Lista de steps del job, en el orden de la API; null si no se conoce.",
                "steps[].number": "Número del step.",
                "steps[].name": "Nombre del step.",
                "steps[].status / steps[].conclusion": "Estado y resultado del step.",
                "steps[].startedAt / steps[].completedAt": "Timestamps válidos del step.",
                "steps[].durationSeconds": "Duración no negativa en segundos.",
                "failedSteps": "Números de steps con failure o timed_out; null si no hay lista de steps, [] si no se identificó ninguno numerado.",
            },
        ),
        (
            "Check annotations",
            {
                "checkRunId": "Identificador extraído de check_run_url.",
                "checkAnnotations": "Lista de diagnósticos estructurados; null si no está disponible o es inválida; [] si está disponible y vacía.",
                "checkAnnotations[].path": "Archivo de código fuente afectado.",
                "checkAnnotations[].startLine / endLine": "Intervalo de líneas del código fuente, no del log.",
                "checkAnnotations[].startColumn / endColumn": "Columnas de código fuente.",
                "checkAnnotations[].level": "Nivel de la anotación (notice, warning, failure u otro).",
                "checkAnnotations[].title / message / rawDetails": "Título, mensaje y detalles del diagnóstico, sin recortar en el manifiesto.",
                "checkAnnotationCounts": "Recuentos notice, warning, failure y other; null si el recurso no está disponible.",
            },
        ),
        (
            "Log, validación y relaciones",
            {
                "sha256": "SHA-256 de los bytes originales del log.",
                "bytes": "Tamaño original en bytes.",
                "lines": "Líneas físicas delimitadas por LF; no añade línea vacía tras un LF final.",
                "patternCounts": "Contadores heurísticos de líneas con patrones (véase tabla inferior).",
                "validationIssues": "Códigos de incidencias detectadas en log y metadatos.",
                "validationStatus": "invalid si hay incidencia fatal del log; suspect si hay otras incidencias; valid si no se detecta ninguna.",
                "metadataAvailable": "Booleano por recurso run, attempt, job, jobs, workflow, annotations: true si su estado es available.",
                "metadataStatus": "Estado por recurso: available, missing, invalid o inconsistent.",
                "relatedGroupId": "Grupo por repositorio y runId.",
                "exactDuplicateGroupId": "SHA-256 si hay varias muestras con bytes idénticos; null en caso contrario.",
            },
        ),
        (
            "Historial de reintentos (retryHistory)",
            {
                "totalRunAttempts": "Número de intentos según run.json.",
                "availableAttempts": "Intentos con jobs.json local válido.",
                "missingOrInvalidAttempts": "Intentos esperados ausentes o con jobs.json inválido/inconsistente.",
                "historyComplete": "Completitud local de los jobs.json esperados; no prueba que GitHub devolviera todas las páginas.",
                "matchingMethod": "Coincidencia única por nombre exacto dentro del run, con SHA completo de 40 caracteres hexadecimales, explícito e igual.",
                "currentIdentityVerified": "Si el job actual tiene identidad y SHA verificables en su lista de jobs.",
                "matchingJobs": "Jobs correspondientes de otros intentos con SHA explícito igual.",
                "matchingJobs[].runAttempt / jobId": "Intento e identificador del job correspondiente.",
                "matchingJobs[].headSha / sameHeadSha": "SHA explícito y confirmación de igualdad; solo se incluyen coincidencias verificadas.",
                "matchingJobs[].status / conclusion": "Estado y resultado del job correspondiente.",
                "matchingJobs[].startedAt / completedAt / durationSeconds": "Tiempos válidos y duración del job correspondiente.",
                "matchingJobs[].executionObserved": "true: step no administrativo iniciado, con estado completed/in_progress y evidencia de ejecución; false: job omitido o todos los steps sustantivos omitidos; null: no se puede establecer.",
                "ambiguousAttempts": "Intentos con posibles coincidencias cuya identidad o SHA no puede verificarse.",
                "ambiguityReasons": "Motivo por número de intento: identidad actual no verificada, nombre duplicado, SHA ausente, inválido o distinto, o identidad contradictoria.",
                "matchingJobAppearedLater": "Existe una entrada correspondiente en un intento posterior.",
                "matchingJobRetried": "Existe evidencia de ejecución efectiva de un job correspondiente posterior.",
                "matchingJobPassedLater": "Existe un job correspondiente posterior completado con success y evidencia de ejecución.",
            },
        ),
    ]
    out = [
        "",
        "## Diccionario de campos: manifest.jsonl",
        "",
        "Una línea JSON por muestra seleccionada. null indica información desconocida, ausente o inválida; una lista vacía disponible no equivale a una lista desconocida. Los tres indicadores finales de retryHistory son trivalentes: true, false (negativa respaldada por la información local) o null.",
    ]
    for title, fields in sections:
        out += ["", f"### {title}", "", "| Campo | Descripción |", "|---|---|"]
        out += [f"| `{key}` | {value} |" for key, value in fields.items()]
    patterns = dict(
        github_group="Marcadores de grupos de GitHub.",
        github_error="Marcadores de error de GitHub.",
        github_warning="Marcadores de advertencia de GitHub.",
        progress="Indicadores de progreso.",
        dependency_download="Actividad de descarga de dependencias.",
        compilation_activity="Actividad de compilación.",
        test_pass="Indicadores de tests exitosos.",
        test_failure="Indicadores de tests fallidos.",
        stack_trace="Fragmentos de trazas.",
        warning="Texto que coincide con advertencias.",
        error="Texto que coincide con errores/excepciones.",
        exit_code="Códigos de salida.",
        network="Indicadores de errores de red/HTTP.",
        timeout="Indicadores de timeout.",
        truncation_marker="Marcadores potenciales de truncado.",
        timestamp="Líneas con timestamp inicial de GitHub.",
        ansi="Líneas con secuencias ANSI reconocidas.",
        blank="Líneas vacías después de limpieza temporal.",
        repeated_lines="Exceso de líneas no vacías idénticas tras retirar timestamps y ANSI.",
    )
    out += ["", "### patternCounts", "", "| Patrón | Descripción |", "|---|---|"]
    out += [f"| `{key}` | {desc} |" for key, desc in patterns.items()]
    out += [
        "",
        "## Diccionario de campos: teacher-metadata.jsonl",
        "",
        "Una línea por cada línea del manifiesto, en el mismo orden. `sampleId` es exactamente `manifest.id`; `metadata` es el objeto que debe recibir el profesor junto al log numerado por el script de etiquetado. No incluye el log, etiquetas, decisiones anteriores simuladas ni capacidades de corrección local.",
        "",
        "| Campo de metadata | Descripción |",
        "|---|---|",
        "| `repo`, `ciProvider`, `headSha`, `jobName`, `workflowName`, `event`, `runAttempt`, `conclusion` | Identidad y contexto del fallo, con la misma semántica que en el manifiesto. |",
        "| `attemptConclusion` | Conclusión del intento; no se ha verificado su disponibilidad al terminar el job. |",
        "| `runnerLabels`, `runnerGroupName`, `jobDurationSeconds` | Entorno declarado y duración. |",
        "| `steps`, `failedSteps` | Steps compactos (number, name, status, conclusion, durationSeconds) y números de steps fallidos. |",
        "| `githubRetryHistory` | Proyección de retryHistory: historyComplete, currentIdentityVerified, matchingJobAppearedLater, matchingJobRetried, matchingJobPassedLater, ambiguousAttempts y matchingJobs. |",
        "| `githubRetryHistory.matchingJobs[]` | runAttempt, sameHeadSha, status, conclusion, executionObserved, durationSeconds y relativeToCurrentAttempt (earlier/later). |",
        "| `checkAnnotations` | Hasta 20 anotaciones failure/warning, priorizando failure, con path, startLine, endLine, level, title, message y rawDetails. Límite adicional de 12.000 caracteres JSON de registros; límites por cadena: path/title 500, message 2.000, rawDetails 1.000. |",
        "| `checkAnnotationCoverage.total / omitted / truncatedRecords` | Total original, registros excluidos y registros incluidos con alguna cadena recortada; null si desconocido. |",
        "| `logIntegrity.possibleTruncation / validationStatus / validationIssues` | Incidencias del archivo y los metadatos; no son etiquetas de causa. |",
        "",
        "Convenciones para interpretar los metadatos: los reintentos históricos son observaciones retrospectivas, no decisiones anteriores de ci-triage; las coordenadas de checkAnnotations corresponden al código fuente, no al log. No se ha verificado la disponibilidad de las check annotations ni de la conclusión del intento en el momento de la decisión.",
        "",
        "El YAML completo, los hashes, las rutas locales, las estadísticas y los identificadores de runners individuales no se envían al profesor. Los diagnósticos originales no recortados están en el manifiesto y en los archivos raw. El contexto del profesor no sustituye al TriageRequest de producción.",
    ]
    return out


def markdown(report):
    s = report["summary"]
    out = [
        "# Auditoría del dataset de logs originales",
        "",
        f"Muestras: **{s['total']}** · Válidas: **{s['valid']}** · Sospechosas: **{s['suspect']}** · Inválidas: **{s['invalid']}**.",
        f"Identidades de job distintas: {report['distinctJobIdentities']}; válidas: {s['distinctValidJobIdentities']}.",
        "",
    ]
    if "runSelection" in report:
        selection = report["runSelection"]
        out += [
            "## Selección: un job-log por run",
            "",
            f"Descubiertas: **{selection['discoveredSamples']}** muestras en **{selection['discoveredRuns']}** runs; seleccionadas: **{selection['selectedSamples']}**; excluidas: **{selection['excludedSamples']}**.",
            f"Runs sin log elegible: {selection['runsWithoutEligibleLog']}. Semilla: {selection['seed']}.",
            "Se agrupa por (repo, runId), incluyendo todos los attempts. Se priorizan muestras valid sobre suspect elegibles, y se elige aleatoriamente entre identidades de job distintas. No se elige por longitud, diagnóstico ni éxito posterior. Las copias legacy no cuentan dos veces.",
            "Se excluyen logs inválidos, sin fallo confirmado o con contradicciones explícitas de identidad. Las muestras excluidas y los motivos constan en runSelection.runs de dataset-audit.json. El historial de reintentos se conserva completo según los metadatos locales.",
            "",
            "| Repositorio | Muestras descubiertas | Runs descubiertos | Seleccionadas | Válidas seleccionadas | Excluidas |",
            "|---|---:|---:|---:|---:|---:|",
        ]
        for repo, counts in selection["byRepository"].items():
            out.append(
                "| "
                + md_cell(repo)
                + " | "
                + " | ".join(
                    str(counts[k])
                    for k in (
                        "discoveredSamples",
                        "discoveredRuns",
                        "selectedSamples",
                        "selectedValid",
                        "excludedSamples",
                    )
                )
                + " |"
            )
        out += [
            "",
            "Las estadísticas restantes se calculan sobre el manifiesto seleccionado, no sobre todos los archivos descubiertos.",
            "",
        ]
    out += ["## Cobertura", ""]
    for title, key in [("Repositorios", "byRepository")]:
        out += [
            f"### {title}",
            "",
            "| Grupo | Total | valid | suspect | invalid | Jobs válidos distintos |",
            "|---|---:|---:|---:|---:|---:|",
        ]
        for k, v in report[key].items():
            out.append(
                f"| {k} | {v['total']} | {v['valid']} | {v['suspect']} | {v['invalid']} | {v['distinctValidJobIdentities']} |"
            )
        out.append("")
    out += [
        "## Tamaño y número de líneas",
        "",
        "| Métrica | N | Mínimo | Mediana | p75 | p90 | p95 | p99 | Máximo |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for label, key in [
        ("Bytes (legibles)", "bytes"),
        ("Líneas (legibles)", "lines"),
        ("Bytes (válidos)", "validBytes"),
        ("Líneas (válidos)", "validLines"),
    ]:
        d = s[key]
        out.append(
            "| "
            + label
            + " | "
            + " | ".join(
                str(d[k]) if d[k] is not None else "—"
                for k in ("count", "min", "median", "p75", "p90", "p95", "p99", "max")
            )
            + " |"
        )
    out += ["", "## Incidencias de validación", "", "| Incidencia | Muestras |", "|---|---:|"]
    out += [f"| {k} | {v} |" for k, v in report["validationIssues"].items()] or ["| Ninguna | 0 |"]
    out += [
        "",
        "## Duplicados y relaciones",
        "",
        f"- Grupos SHA-256 idénticos: {len(report['exactDuplicates'])}; copias adicionales: {report['exactDuplicateExcess']}.",
        f"- Identidades de job repetidas: {len(report['duplicateJobIdentities'])}.",
        f"- Grupos de jobs relacionados por run: {len(report['relatedRunGroups'])}.",
        f"- Grupos de jobs del mismo intento (posibles jobs matriciales): {len(report['relatedSameAttemptGroups'])}.",
        f"- Grupos de jobs relacionados por commit y repositorio: {len(report['relatedCommitGroups'])}.",
        "",
        "Los miembros de cada grupo de muestras seleccionadas están en `dataset-audit.json`. No se elimina ningún archivo original. El manifiesto global es la entrada del etiquetado y la verificación; la partición se realiza después de anotar y curar.",
        "",
        "## Metadatos",
        "",
        "| Recurso | Disponible | Ausente | Inválido | Inconsistente |",
        "|---|---:|---:|---:|---:|",
    ]
    for k, v in report["metadataAvailability"].items():
        out.append(
            f"| {k} | {v.get('available', 0)} | {v.get('missing', 0)} | {v.get('invalid', 0)} | {v.get('inconsistent', 0)} |"
        )
    h = report["retryHistory"]
    out += [
        "",
        "## Reintentos",
        "",
        f"Historial completo: {h['completeLogs']} muestras. Más de un intento: {h['multipleAttemptsLogs']} muestras.",
        "",
        "| Indicador | Sí | No | Desconocido |",
        "|---|---:|---:|---:|",
    ]
    for k in ("matchingJobAppearedLater", "matchingJobRetried", "matchingJobPassedLater"):
        v = h[k]
        out.append(f"| {k} | {v['yes']} | {v['no']} | {v['unknown']} |")
    out += ["", "## Cobertura temporal", "", "| Mes de creación del run | Muestras |", "|---|---:|"]
    out += [f"| {k} | {v} |" for k, v in report["temporalCoverage"]["logsByMonth"].items()]
    out += [
        "",
        f"Frecuencias calculadas sobre {report['frequencySampleCount']} muestras válidas o sospechosas legibles; las categorías se solapan.",
    ]
    for title, key in [("Patrones de salida", "outputPatterns")]:
        out += ["", f"## {title}", "", "| Patrón | Logs | Líneas |", "|---|---:|---:|"]
        for k, v in sorted(
            report[key].items(), key=lambda item: (-item[1]["logs"], -item[1]["lines"], item[0])
        ):
            out.append(f"| {k} | {v['logs']} | {v['lines']} |")
    out += execution_markdown(report)
    out += field_dictionary()
    out += ["", "## Limitaciones y convenciones", ""] + ["- " + x for x in report["limitations"]]
    return "\n".join(out) + "\n"


def write_atomic(path, text):
    tmp = path.with_suffix(path.suffix + ".part")
    try:
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--seed", type=int, default=SELECTION_SEED, help="Reproducible selection seed (default: 42)"
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        help="Output directory (default: $DATASETS_DIR/raw_gh_logs/audit/)",
    )
    args = parser.parse_args(argv)
    if not os.environ.get("DATASETS_DIR"):
        parser.error("Missing DATASETS_DIR")
    datasets = Path(os.environ["DATASETS_DIR"]).expanduser().resolve()
    root = datasets / "raw_gh_logs"
    if not root.is_dir():
        parser.error(f"Missing directory: {root}")
    resolved_root = root.resolve()
    reserved_output = resolved_root / "audit"
    output = (args.output_dir or default_output()).expanduser().resolve()
    if output == resolved_root or (resolved_root in output.parents and output != reserved_output):
        parser.error("Inside raw_gh_logs, output is allowed only in the reserved audit/ directory")
    try:
        rows = []
        for entry in discover(root):
            rows.append(audit_sample(entry, datasets))
            if len(rows) % 25 == 0:
                print(f"Auditadas {len(rows)} muestras", file=sys.stderr)
        discovered = rows
        # All samples are audited first, preserving complete retry metadata.
        rows, selection = select_one_per_run(discovered, args.seed)
        report = make_report(rows)
        report["runSelection"] = selection
        report["limitations"].append(
            "One representative per repository/run; distinct runs may still share a commit or failure. Selection changes the sampling distribution, not the original files."
        )
        output.mkdir(parents=True, exist_ok=True)
        write_atomic(
            output / "manifest.jsonl",
            "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in rows),
        )
        write_atomic(
            output / "teacher-metadata.jsonl",
            "".join(
                json.dumps(teacher_metadata(r), ensure_ascii=False, sort_keys=True) + "\n"
                for r in rows
            ),
        )
        write_atomic(
            output / "dataset-audit.json",
            json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        )
        write_atomic(output / "dataset-audit.md", markdown(report))
    except (OSError, ValueError) as exc:
        print(f"Audit failed: {exc}", file=sys.stderr)
        return 1
    s = report["summary"]
    print(
        f"Muestras: {s['total']} | valid: {s['valid']} | suspect: {s['suspect']} | invalid: {s['invalid']}"
    )
    print(
        f"Descubiertas: {selection['discoveredSamples']} | runs: {selection['discoveredRuns']} | excluidas: {selection['excludedSamples']} | runs sin log elegible: {selection['runsWithoutEligibleLog']}"
    )
    print(f"Resultados: {output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
