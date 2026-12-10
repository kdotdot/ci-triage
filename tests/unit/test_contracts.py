"""Unit tests for the public ci-triage contract; no models or network needed."""

import pytest
from pydantic import ValidationError

from ci_triage.contracts import Action, Cause, TriageRequest, TriageResult


@pytest.fixture
def request_payload():
    return {
        "repo": "owner/repo",
        "ciProvider": "github-actions",
        "headSha": "abc123",
        "jobName": "test",
        "log": "Running tests\nAssertionError\n",
        "previousAttempts": [{"headSha": "abc123", "cause": "infra", "action": "retry"}],
    }


@pytest.fixture
def result_payload():
    return {
        "cause": "test",
        "action": "escalate",
        "confidence": 0.9,
        "evidence": [{"line": 2, "text": "AssertionError"}],
        "summary": "Test assertion failed.",
        "model": {"name": "rules", "version": "0.1.0"},
        "latencyMs": 5,
    }


def test_request_roundtrip(request_payload):
    request = TriageRequest.model_validate(request_payload)
    assert request.head_sha == "abc123"
    assert request.previous_attempts[0].action is Action.RETRY
    assert request.model_dump(mode="json", by_alias=True) == request_payload


def test_result_roundtrip(result_payload):
    result = TriageResult.model_validate(result_payload)
    assert result.cause is Cause.TEST
    assert result.latency_ms == 5
    assert result.model_dump(mode="json", by_alias=True) == result_payload


def test_python_field_names():
    request = TriageRequest(
        repo="owner/repo",
        ci_provider="github-actions",
        head_sha="abc123",
        job_name="test",
        log="",
        previous_attempts=[],
    )
    assert request.model_dump(mode="json", by_alias=True)["previousAttempts"] == []


@pytest.mark.parametrize(
    "field,value",
    [
        ("ciProvider", "gitlab"),
        ("previousAttempts", None),
        ("previousAttempts", [{"headSha": "abc", "cause": "other", "action": "retry"}]),
        ("previousAttempts", [{"headSha": "abc", "cause": "infra", "action": "ignore"}]),
        ("log", 123),
        ("headSha", 123),
        ("unexpected", True),
    ],
)
def test_invalid_request(request_payload, field, value):
    request_payload[field] = value
    with pytest.raises(ValidationError):
        TriageRequest.model_validate(request_payload)


def test_history_required(request_payload):
    del request_payload["previousAttempts"]
    with pytest.raises(ValidationError):
        TriageRequest.model_validate(request_payload)


@pytest.mark.parametrize(
    "field,value",
    [
        ("cause", "network"),
        ("action", "ignore"),
        ("confidence", -0.01),
        ("confidence", 1.01),
        ("confidence", float("nan")),
        ("confidence", "0.9"),
        ("confidence", True),
        ("evidence", [{"line": 1, "text": "x"}] * 21),
        ("evidence", [{"line": 0, "text": "x"}]),
        ("evidence", [{"line": 1.5, "text": "x"}]),
        ("evidence", [{"line": True, "text": "x"}]),
        ("summary", "x" * 501),
        ("latencyMs", -1),
        ("latencyMs", float("inf")),
        ("model", {"name": "rules"}),
        ("unexpected", True),
    ],
)
def test_invalid_result(result_payload, field, value):
    result_payload[field] = value
    with pytest.raises(ValidationError):
        TriageResult.model_validate(result_payload)


@pytest.mark.parametrize("confidence", [0, 1])
def test_result_boundaries(result_payload, confidence):
    result_payload.update(
        confidence=confidence,
        evidence=[{"line": n, "text": "x"} for n in range(1, 21)],
        summary="x" * 500,
        latencyMs=0,
    )
    TriageResult.model_validate(result_payload)


def test_empty_evidence_is_valid(result_payload):
    result_payload.update(cause="unknown", evidence=[], confidence=0)
    TriageResult.model_validate(result_payload)
