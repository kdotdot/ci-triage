"""Evaluate compressor + diagnoser + decision-policy combinations."""

from time import perf_counter

from ci_triage.contracts import Action

from . import diagnosis


def evaluate(request, *, policy, **components):
    outcome = diagnosis.evaluate(request, **components)
    start = perf_counter()
    action = policy.decide(outcome.diagnosis, head_sha=request.head_sha, previous_attempts=request.previous_attempts)
    elapsed = (perf_counter() - start) * 1000
    outcome.action = Action(action)
    outcome.details["decision_ms"] = elapsed
    outcome.details["latency_ms"] += elapsed
    return outcome


def main():
    from .runner import main as run

    run(default_stage="decision")


if __name__ == "__main__":
    main()
