"""Read frozen split manifests and load inputs and targets separately."""

import json
from collections.abc import Callable, Iterator
from pathlib import Path, PurePosixPath
from typing import Any

from .contracts import AnnotationRecord, PreviousAttempt, TriageRequest
from .models import Split
from .paths import DATASETS_DIR

type LabeledSample = tuple[TriageRequest, AnnotationRecord]
type HistoryProvider = Callable[[str], list[PreviousAttempt]]


class Dataloader:
    """Load only the requested split, without modifying the dataset.

    GitHub retryHistory is not a history of ci-triage decisions. Callers
    must explicitly choose the first-triage scenario or supply a trusted,
    point-in-time history of previous triage decisions by sample ID.
    """

    def __init__(
        self,
        dataset_dir: Path = DATASETS_DIR / "failed_gh_ci",
        *,
        assume_first_triage: bool = False,
        history_provider: HistoryProvider | None = None,
    ) -> None:
        if assume_first_triage == (history_provider is not None):
            raise ValueError("Choose exactly one: assume_first_triage=True or history_provider")
        self.dataset_dir = Path(dataset_dir).expanduser().resolve()
        self._history_provider = history_provider

    def _manifest_rows(self, split: Split) -> Iterator[dict[str, Any]]:
        split = Split(split)
        manifest = self.dataset_dir / "splits" / f"{split.value}_manifest.jsonl"
        seen: set[str] = set()
        with manifest.open(encoding="utf-8") as file:
            for number, line in enumerate(file, start=1):
                if not line.strip():
                    continue
                try:
                    row = json.loads(line)
                    if not isinstance(row, dict):
                        raise ValueError("Expected a JSON object")
                    sample_id = row["id"]
                    if not isinstance(sample_id, str) or not sample_id:
                        raise ValueError("Invalid sample ID")
                    if sample_id in seen:
                        raise ValueError(f"Duplicate sample ID: {sample_id}")
                except (KeyError, ValueError) as exc:
                    raise ValueError(f"{manifest}:{number}: {exc}") from exc
                seen.add(sample_id)
                yield row

    def _resolve_path(self, value: str, expected_dir: str) -> Path:
        """Resolve manifest paths relative to DATASETS_DIR, safely.

        The manifest uses failed_gh_ci/logs/... and
        failed_gh_ci/annotations/... even if the local root was renamed.
        """
        if not isinstance(value, str) or "\\" in value:
            raise ValueError(f"Invalid manifest path: {value!r}")
        relative = PurePosixPath(value)
        parts = relative.parts
        if relative.is_absolute() or ".." in parts or len(parts) < 3 or parts[:2] != ("failed_gh_ci", expected_dir):
            raise ValueError(f"Invalid {expected_dir} path: {value!r}")
        path = self.dataset_dir.joinpath(*parts[1:]).resolve()
        expected_root = self.dataset_dir / expected_dir
        if not path.is_relative_to(expected_root):
            raise ValueError(f"Path escapes {expected_dir}: {value!r}")
        if not path.is_file():
            raise FileNotFoundError(path)
        return path

    def _load_row(self, row: dict[str, Any]) -> LabeledSample:
        sample_id = row["id"]
        try:
            log_path = self._resolve_path(row["rawPath"], "logs")
            annotation_path = self._resolve_path(row["annotationPath"], "annotations")

            # Avoid universal newline conversion: preserve original log text.
            log = log_path.read_bytes().decode("utf-8")
            record = AnnotationRecord.model_validate_json(annotation_path.read_bytes())
            if record.sampleId != sample_id:
                raise ValueError("Annotation sampleId does not match manifest id")
            if record.reviewStatus == "rejected":
                raise ValueError("Rejected annotation in frozen split")
            line_count = len(log.splitlines())
            if any(line > line_count for line in record.annotation.evidenceLines):
                raise ValueError("Evidence line exceeds log length")

            history = (
                self._history_provider(sample_id)
                if self._history_provider is not None
                else []  # Explicit first-triage scenario, never inferred from GitHub.
            )
            # Explicit allowlist: no familyId, annotations, retryHistory, or
            # other retrospective metadata can enter the inference request.
            sample = TriageRequest.model_validate(
                {
                    "repo": row["repo"],
                    "ciProvider": row["ciProvider"],
                    "headSha": row["headSha"],
                    "jobName": row["jobName"],
                    "log": log,
                    "previousAttempts": history,
                }
            )
            return sample, record
        except (KeyError, ValueError, OSError) as exc:
            raise ValueError(f"Cannot load sample {sample_id}: {exc}") from exc

    def iter_samples(self, split: Split, sample_ids: list[str] | None = None) -> Iterator[LabeledSample]:
        """Filter manifest IDs before opening logs, annotations or requesting history."""
        split = Split(split)
        if sample_ids is not None and (
            not sample_ids
            or any(not isinstance(s, str) or not s for s in sample_ids)
            or len(sample_ids) != len(set(sample_ids))
        ):
            raise ValueError("sample_ids must be nonempty and unique strings")
        wanted = set(sample_ids) if sample_ids is not None else None
        # Validate the whole manifest and selection before yielding any samples.
        rows = [row for row in self._manifest_rows(split) if wanted is None or row["id"] in wanted]
        if wanted is not None and wanted != {row["id"] for row in rows}:
            raise ValueError(f"Samples not present in {split.value}: {sorted(wanted - {row['id'] for row in rows})}")
        for row in rows:
            yield self._load_row(row)

    def load_samples(self, split: Split) -> list[LabeledSample]:
        """Materialize the requested split in memory."""
        return list(self.iter_samples(split))

    def load_sample(self, sample_id: str, split: Split) -> LabeledSample:
        """Load one sample, restricted to the explicitly requested split."""
        match = None
        for row in self._manifest_rows(split):
            if row["id"] == sample_id:
                match = row
        if match is None:
            raise KeyError(f"TriageRequest {sample_id!r} not found in {split!s}")
        return self._load_row(match)
