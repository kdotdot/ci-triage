import pytest

from ci_triage.compression.compressors.base_compressor import BaseCompressor
from ci_triage.compression.compressors.identity_compressor import IdentityCompressor
from ci_triage.compression.compressors.positive_rule_compressor import PositiveRuleCompressor
from ci_triage.contracts import AnnotationRecord, TriageRequest
from ci_triage.models import CompressedLog, CompressionBlock, Diagnosis, LogLine, ProcessedLog
from evaluation.common import Outcome
from evaluation.end_to_end import evaluate
from evaluation.metrics import report_groups, score
from tests.helpers import CharacterTokenizer


@pytest.mark.parametrize("compressor", [BaseCompressor(), PositiveRuleCompressor()])
@pytest.mark.parametrize("log", ["", "hello\r\nworld\r\n", "x" * 500, "setup\nerror TS2322: bad type\n" * 100])
def test_compressors_obey_budget_and_preserve_originals(compressor, log):
    tokenizer = CharacterTokenizer()
    compressed = compressor.compress_log(log, tokenizer, 80)
    assert compressed.get_n_tokens(tokenizer) <= 80
    assert compressed.render() == "\n".join(f"{line.line_number} {line.content}" for line in compressed.text)
    for line in compressed.get_original_lines():
        assert line.content == log.splitlines()[line.line_number - 1]


def test_overlapping_blocks_render_once_with_original_coordinates():
    compressed = CompressedLog(
        raw_log="a\nb\nc\n",
        processed_log=ProcessedLog(lines=[LogLine(line_number=i, content=t) for i, t in enumerate(["a", "b", "c"], 1)]),
        selected_blocks=[
            CompressionBlock(start=0, end=1, matched_rules=[]),
            CompressionBlock(start=1, end=2, matched_rules=[]),
        ],
    )
    assert compressed.render() == "1 a\n2 b\n3 c"
    assert [line.line_number for line in compressed.get_original_lines()] == [1, 2, 3]
    assert (
        IdentityCompressor().compress_log("long text", CharacterTokenizer(), 1).get_n_tokens(CharacterTokenizer()) > 1
    )


def request():
    return TriageRequest(
        repo="o/r",
        ciProvider="github-actions",
        headSha="sha",
        jobName="test",
        log="error",
        previousAttempts=[{"headSha": "sha", "cause": "infra", "action": "retry"}],
    )


def record(cause="test"):
    return AnnotationRecord(
        schemaVersion="1",
        sampleId="sample",
        annotation={"cause": cause, "action": "escalate", "rootCause": None, "evidenceLines": [1]},
        createdAt="2026-12-11T00:00:00Z",
        modelName=None,
        promptVersion=None,
        reviewStatus="verified",
    )


def test_decision_cost_and_safety_use_true_cause():
    from ci_triage.contracts import Action

    outcome = Outcome(
        diagnosis=Diagnosis(cause="flaky", confidence=0.99, evidence_lines=[1]),
        action=Action.RETRY,
        details={"latency_ms": 1},
    )
    row = score(outcome, request(), record())
    assert row["cost_min_eur"] == 3.15
    assert row["retry_guard_violation"] is True
    summary = report_groups(
        [{**row, "status": "ok", "expected_cause": "test", "reviewStatus": "verified", "expected_evidence": [1]}]
    )["all"]["decision"]
    assert summary["real_failure_retry_rate"] == 1
    assert summary["empirical_retry_constraint_met"] is False
    outcome.action = Action.LOCAL_FIX
    assert score(outcome, request(), record())["cost_scenario_eur"] is None
    assert score(outcome, request(), record())["cost_max_eur"] == 1.15
    assert score(outcome, request(), record(), 0.8)["cost_scenario_eur"] == pytest.approx(0.35)


def test_end_to_end_invokes_pipeline_and_validates_evidence():
    class Pipeline:
        calls = 0
        text = "error"

        def run(self, req):
            self.calls += 1
            return {
                "cause": "test",
                "action": "escalate",
                "confidence": 0.9,
                "evidence": [{"line": 1, "text": self.text}],
                "summary": "failed",
                "model": {"name": "custom", "version": "1"},
                "latencyMs": 0.1,
            }

    pipeline = Pipeline()
    outcome = evaluate(request(), pipeline=pipeline)
    assert pipeline.calls == 1 and outcome.result.model.name == "custom"
    pipeline.text = "invented"
    with pytest.raises(ValueError, match="not literal"):
        evaluate(request(), pipeline=pipeline)


def test_diagnoser_cannot_reference_discarded_lines():
    from types import SimpleNamespace

    from ci_triage.contracts import ModelInfo
    from ci_triage.pipeline import TriagePipeline

    compressed = IdentityCompressor().compress_log("first\nsecond", CharacterTokenizer(), 100)
    compressed.selected_blocks = [CompressionBlock(start=0, end=0, matched_rules=[])]
    pipeline = TriagePipeline(
        SimpleNamespace(compress_log=lambda *a: compressed),
        SimpleNamespace(classify=lambda _: Diagnosis(cause="test", confidence=0.9, evidence_lines=[2])),
        object(),
        ModelInfo(name="test", version="1"),
        tokenizer=CharacterTokenizer(),
    )
    with pytest.raises(ValueError, match="not supplied"):
        evaluate(request(), pipeline=pipeline)


@pytest.mark.parametrize("log", ["a\rb\r", "a\r\nb\r\n", "a\u2028b"])
def test_compression_line_counts_match_original_coordinates(log):
    from ci_triage.contracts import ModelInfo
    from ci_triage.decision.rule_based_policy import RuleBasedDecisionPolicy
    from ci_triage.diagnosis.rule_based_diagnoser import RuleBasedDiagnoser
    from ci_triage.pipeline import TriagePipeline

    pipeline = TriagePipeline(
        IdentityCompressor(),
        RuleBasedDiagnoser(),
        RuleBasedDecisionPolicy(),
        ModelInfo(name="rules", version="1"),
        tokenizer=CharacterTokenizer(),
    )
    outcome = evaluate(request().model_copy(update={"log": log}), pipeline=pipeline)
    assert outcome.details["compression"]["raw_lines"] == 2
    assert outcome.details["compression"]["line_retention_rate"] == 1


def test_undefined_safety_and_partial_failures():
    from ci_triage.contracts import Action

    outcome = Outcome(
        diagnosis=Diagnosis(cause="lint", confidence=1), action=Action.ESCALATE, details={"latency_ms": 1}
    )
    row = {
        **score(outcome, request(), record("lint")),
        "status": "ok",
        "expected_cause": "lint",
        "reviewStatus": "verified",
        "expected_evidence": [1],
    }
    assert report_groups([row])["all"]["decision"]["real_failure_retry_rate"] is None
    row["expected_cause"] = "test"
    error = {"status": "error", "expected_cause": "test", "reviewStatus": "verified", "error_type": "ValueError"}
    decision = report_groups([row, error])["all"]["decision"]
    assert decision["real_failure_retry_rate"] == 0
    assert decision["real_failures_evaluated"] == 1 and decision["real_failures_attempted"] == 2
    assert decision["empirical_retry_constraint_met"] is None
