"""Configured pipelines from raw CI logs through evidence and final action."""

import pytest

from ci_triage.configuration import build_pipeline, load_pipeline, load_pipeline_config
from ci_triage.configuration.factory import close_components
from ci_triage.contracts import TriageRequest, TriageResult
from ci_triage.pipeline import PipelineTrace
from ci_triage.runtime import run_safely

RULE_PIPELINES = ["identity-rules", "head-tail-rules", "positive-rules"]


@pytest.mark.parametrize("pipeline_name", RULE_PIPELINES)
@pytest.mark.parametrize(
    "log,cause,action,lines",
    [
        ("setup\nerror TS2322: incompatible types", "type", "escalate", [2]),
        ("setup\nsrc/main.py:1:1: F401 unused import", "lint", "local-fix", [2]),
        ("setup\nnpm ERR! code ERESOLVE", "build", "escalate", [2]),
        ("setup\nE   AssertionError: expected 1 got 2", "test", "escalate", [2]),
        ("setup\nThe runner lost communication", "infra", "escalate", [2]),
        ("setup\nProcess completed with exit code 1.", "unknown", "escalate", []),
        ("", "unknown", "escalate", []),
        ("tests/test_api.py::test_get RERUN\ntests/test_api.py::test_get PASSED", "flaky", "retry", [1, 2]),
    ],
)
def test_configured_rules(backend, request_payload, pipeline_name, log, cause, action, lines):
    pipeline = load_pipeline(pipeline_name)
    try:
        request = TriageRequest.model_validate({**request_payload, "log": log})
        trace = PipelineTrace()
        result = pipeline.run(request, trace=trace)
        assert (result.cause, result.action) == (cause, action)
        assert [item.model_dump() for item in result.evidence] == [
            {"line": n, "text": log.splitlines()[n - 1]} for n in lines
        ]
        assert result.model == pipeline.model_info
        assert TriageResult.model_validate_json(result.model_dump_json(by_alias=True)) == result
        assert set(trace.timings) == {"compression_ms", "diagnosis_ms", "decision_ms"}
        assert all(value >= 0 for value in trace.timings.values())
        assert trace.compressed.raw_log == log
        if pipeline_name != "identity-rules":
            assert trace.compressed.get_n_tokens(trace.tokenizer) <= trace.budget
    finally:
        close_components(pipeline)
    assert len(backend.instances) == 1 and backend.instances[0].closed


@pytest.mark.parametrize("pipeline_name", RULE_PIPELINES)
@pytest.mark.parametrize(
    "history,action",
    [
        ([], "retry"),
        ([{"headSha": "sha", "cause": "flaky", "action": "retry"}], "escalate"),
        ([{"headSha": "sha", "cause": "infra", "action": "retry"}], "escalate"),
        ([{"headSha": "old-sha", "cause": "flaky", "action": "retry"}], "retry"),
        ([{"headSha": "sha", "cause": "flaky", "action": "escalate"}], "retry"),
    ],
)
def test_retry_guard_uses_real_diagnosis_and_commit_history(backend, request_payload, pipeline_name, history, action):
    request = TriageRequest.model_validate(
        {
            **request_payload,
            "log": "tests/test_api.py::test_get RERUN\ntests/test_api.py::test_get PASSED",
            "previousAttempts": history,
        }
    )
    pipeline = load_pipeline(pipeline_name)
    try:
        result = pipeline.run(request)
        assert result.cause == "flaky" and result.action == action
        assert [item.line for item in result.evidence] == [1, 2]
    finally:
        close_components(pipeline)


def test_compression_budget_keeps_original_evidence(backend, request_payload):
    diagnostic = "2026-12-11T12:00:00Z \x1b[31merror TS2322: tipo inválido\x1b[0m"
    request = TriageRequest.model_validate(
        {
            **request_payload,
            "log": "x" * 4000 + "\r\n" + diagnostic + "\r\n" + "x" * 4000,
        }
    )
    config = load_pipeline_config("positive-rules")
    config.compression_max_tokens = 128
    pipeline = build_pipeline(config)
    try:
        trace = PipelineTrace()
        result = pipeline.run(request, trace=trace)
        assert result.cause == "type" and result.action == "escalate"
        assert [item.model_dump() for item in result.evidence] == [{"line": 2, "text": diagnostic}]
        assert trace.compressed.get_n_tokens(trace.tokenizer) <= 128
        assert trace.compressed.render() == "2 error TS2322: tipo inválido"
    finally:
        close_components(pipeline)


@pytest.mark.parametrize("stage", ["compressor", "classifier", "policy"])
def test_runtime_escalates_component_failure(backend, request_payload, monkeypatch, caplog, stage):
    pipeline = load_pipeline("positive-rules")
    method = {"compressor": "compress_log", "classifier": "classify", "policy": "decide"}[stage]

    def fail(*args, **kwargs):
        raise RuntimeError(f"{stage} unavailable")

    monkeypatch.setattr(getattr(pipeline, stage), method, fail)
    try:
        result = run_safely(pipeline, TriageRequest.model_validate(request_payload))
        assert result.cause == "unknown" and result.action == "escalate"
        assert result.confidence == 0 and result.evidence == []
        assert result.model == pipeline.model_info
        assert result.latency_ms >= 0
        assert f"{stage} unavailable" in caplog.text
    finally:
        close_components(pipeline)
