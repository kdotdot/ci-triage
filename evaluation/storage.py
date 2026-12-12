"""Bounded-memory dataset snapshot and durable result records."""

import hashlib
import json
import os
import sqlite3
from itertools import islice
from pathlib import Path

from ci_triage.contracts import AnnotationRecord, TriageRequest


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def digest(value):
    return hashlib.sha256(value).hexdigest()


def file_hash(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write_json(path, value):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
    temporary.replace(path)


class Snapshot:
    """Freeze selected inputs once on temporary disk, without retaining all logs in RAM."""

    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.execute("CREATE TABLE samples (id TEXT PRIMARY KEY, request TEXT, record TEXT, identity TEXT)")
        self.count = 0
        self.fingerprint = None

    def close(self):
        self.db.close()

    def prepare(self, loader, split, sample_ids, seed, *, limit=None):
        self.seed = seed
        fingerprint = hashlib.sha256()
        samples = loader.iter_samples(split, sample_ids=sample_ids)
        for request, record in islice(samples, limit):
            request_json = canonical(request.model_dump(mode="json", by_alias=True))
            record_json = canonical(record.model_dump(mode="json"))
            identity = {
                "sampleId": record.sampleId,
                "reviewStatus": record.reviewStatus.value,
                "log_sha256": digest(request.log.encode("utf-8")),
                "request_sha256": digest(request_json.encode()),
                "annotation_sha256": digest(record_json.encode()),
                "seed": int(digest(f"{seed}:{record.sampleId}".encode())[:8], 16),
                "expected_cause": record.annotation.cause.value,
                "expected_action": record.annotation.action.value,
                "expected_evidence": record.annotation.evidenceLines,
                "expected_root_cause": record.annotation.rootCause,
            }
            encoded = canonical(identity)
            fingerprint.update(encoded.encode() + b"\n")
            self.db.execute(
                "INSERT INTO samples VALUES (?, ?, ?, ?)", (record.sampleId, request_json, record_json, encoded)
            )
            self.count += 1
        if not self.count:
            raise ValueError("Empty evaluation selection")
        self.db.commit()
        self.fingerprint = fingerprint.hexdigest()

    def identities(self):
        return [json.loads(row[0]) for row in self.db.execute("SELECT identity FROM samples ORDER BY rowid")]

    def __iter__(self):
        for request, record, identity in self.db.execute(
            "SELECT request, record, identity FROM samples ORDER BY rowid"
        ):
            yield (
                TriageRequest.model_validate_json(request),
                AnnotationRecord.model_validate_json(record),
                json.loads(identity),
            )


def read_predictions(path, *, repair_tail=False):
    """Only a final unterminated record may be discarded after an interrupted write."""
    if not path.exists():
        return []
    rows = []
    with path.open("rb") as file:
        valid_end = 0
        for line in file:
            if not line.endswith(b"\n"):
                if not repair_tail:
                    raise ValueError(f"Incomplete prediction record: {path}")
                break
            row = json.loads(line)
            checksum = row.pop("record_sha256", None)
            if checksum != digest(canonical(row).encode()):
                raise ValueError(f"Prediction checksum mismatch: {path}")
            rows.append(row)
            valid_end = file.tell()
    if repair_tail and path.stat().st_size != valid_end:
        with path.open("r+b") as file:
            file.truncate(valid_end)
    return rows


def append_prediction(file, row):
    file.write(canonical({**row, "record_sha256": digest(canonical(row).encode())}) + "\n")
    file.flush()
    os.fsync(file.fileno())
