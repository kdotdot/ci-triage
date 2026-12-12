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
