from dataclasses import dataclass, field

from ci_triage.contracts import Action, TriageResult
from ci_triage.models import CompressedLog, Diagnosis


@dataclass
class Outcome:
    details: dict = field(default_factory=dict)
    compressed: CompressedLog | None = None
    diagnosis: Diagnosis | None = None
    action: Action | None = None
    result: TriageResult | None = None


def validate_diagnosis(diagnosis, compressed):
    diagnosis = Diagnosis.model_validate(diagnosis)
    if not set(diagnosis.evidence_lines) <= {line.line_number for line in compressed.text}:
        raise ValueError("Diagnostic evidence references lines not supplied to the diagnoser")
    return diagnosis
