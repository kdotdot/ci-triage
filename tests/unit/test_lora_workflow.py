import json
import runpy
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from ci_triage.compression.compressors.positive_rule_compressor import PositiveRuleCompressor
from ci_triage.configuration import load_pipeline_config
from ci_triage.contracts import AnnotationRecord, ModelInfo, TriageRequest
from ci_triage.decision.rule_based_policy import RuleBasedDecisionPolicy
from ci_triage.diagnosis.llama_cpp_diagnoser import LlamaCppDiagnoser
from ci_triage.diagnosis.qwen_prompt import SYSTEM_PROMPT, compression_settings, prompt_tokens, render_lines
from ci_triage.models import LogLine
from ci_triage.pipeline import TriagePipeline
from evaluation.config import Suite
from evaluation.end_to_end import evaluate

ROOT = Path(__file__).resolve().parents[2]
TRAIN = runpy.run_path(str(ROOT / "training/train-lora.py"))
EXPORT = runpy.run_path(str(ROOT / "training/export_gguf.py"))


class Backend:
    def tokenize(self, text, *, add_bos, special):
        assert not add_bos
        return list(text)


@pytest.fixture
def diagnoser(monkeypatch):
    class Model(Backend):
        def __init__(self, **kwargs):
            self.context = kwargs["n_ctx"]
            self.payload = {
                "cause": "type",
                "evidence_lines": [2],
                "root_cause": "Type error",
                "proposed_action": "escalate",
            }
            self.calls = 0

        def create_completion(self, **kwargs):
            self.calls += 1
            assert len(kwargs["prompt"]) + kwargs["max_tokens"] <= self.context
            assert kwargs["temperature"] == 0.0
            return {"choices": [{"text": json.dumps(self.payload)}]}

    def grammar(schema, **kwargs):
        schema = json.loads(schema)
        assert "confidence" not in schema["properties"]
        assert "confidence" not in schema["required"]
        return schema

    monkeypatch.setitem(
        sys.modules, "llama_cpp", SimpleNamespace(Llama=Model, LlamaGrammar=SimpleNamespace(from_json_schema=grammar))
    )
    return LlamaCppDiagnoser(n_ctx=1800, max_tokens=192)


def request():
    return TriageRequest(
        repo="o/r",
        ciProvider="github-actions",
        headSha="sha",
        jobName="check",
        log="x" * 2000 + "\nerror TS2322: bad type\n" + "x" * 2000,
        previousAttempts=[],
    )


def test_shared_budget_in_pipeline_and_evaluation(diagnoser):
    # Deliberately incompatible caller tokenizer: the diagnoser must supply its vocabulary.
    wrong_tokenizer = object()
    compressor = PositiveRuleCompressor()
    pipeline = TriagePipeline(
        compressor,
        diagnoser,
        RuleBasedDecisionPolicy(),
        ModelInfo(name="qwen", version="poc"),
        tokenizer=wrong_tokenizer,
        max_tokens=4096,
    )
    result = pipeline.run(request())
    outcome = evaluate(request(), pipeline=pipeline)
    assert result.cause == outcome.diagnosis.cause == "type"
    assert result.confidence == outcome.diagnosis.confidence == 1.0
    assert diagnoser.model.calls == 2
    tokenizer, budget = compression_settings(diagnoser.model, 1800, 192, 4096)
    assert budget + len(prompt_tokens(diagnoser.model, "")) + 192 == 1800
    assert outcome.compressed.get_n_tokens(tokenizer) <= budget
    assert outcome.compressed.render() == render_lines(outcome.compressed.text)
    assert "confidence" not in SYSTEM_PROMPT


@pytest.mark.parametrize(
    "payload",
    [
        [],
        {"cause": "type", "confidence": 0.5},
    ],
)
def test_fallback_keeps_poc_confidence(diagnoser, payload):
    diagnoser.model.payload = payload
    result = diagnoser.diagnose([LogLine(line_number=2, content="error TS2322: bad type")])
    assert result.cause == "unknown" and result.confidence == 1.0
    assert diagnoser.diagnose([]).confidence == 1.0


@pytest.mark.parametrize("evidence_lines", [[99], []])
@pytest.mark.parametrize("cause,proposed_action", [("type", "retry"), ("flaky", "retry"), ("lint", "local-fix")])
def test_missing_valid_evidence_preserves_cause_but_forces_escalation(
    diagnoser, evidence_lines, cause, proposed_action
):
    diagnoser.model.payload = {
        "cause": cause,
        "evidence_lines": evidence_lines,
        "root_cause": "Reported failure",
        "proposed_action": proposed_action,
    }
    diagnosis = diagnoser.diagnose([LogLine(line_number=2, content="error TS2322: bad type")])
    assert diagnosis.cause == cause
    assert diagnosis.confidence == 1.0
    assert diagnosis.root_cause == "Reported failure"
    assert diagnosis.evidence_lines == []
    assert diagnosis.proposed_action == "escalate"

    pipeline = TriagePipeline(
        PositiveRuleCompressor(),
        diagnoser,
        RuleBasedDecisionPolicy(),
        ModelInfo(name="qwen", version="poc"),
        tokenizer=object(),  # The diagnoser supplies its own tokenizer.
    )
    result = pipeline.run(request())
    assert result.cause == cause
    assert result.action == "escalate"
    assert result.evidence == []


def test_invalid_citations_do_not_discard_valid_evidence(diagnoser):
    diagnoser.model.payload["evidence_lines"] = [99, 2, 2, -1]
    result = diagnoser.diagnose([LogLine(line_number=2, content="error TS2322: bad type")])
    assert result.cause == "type" and result.confidence == 1.0
    assert result.evidence_lines == [2]
    assert result.root_cause == "Type error"


def test_training_prepares_same_prompt_and_loss_mask(monkeypatch):
    record = AnnotationRecord(
        schemaVersion="1",
        sampleId="sample",
        createdAt="2026-12-11T00:00:00Z",
        modelName=None,
        promptVersion=None,
        reviewStatus="verified",
        annotation={"cause": "type", "action": "escalate", "rootCause": "Type error", "evidenceLines": [2]},
    )
    prepare = TRAIN["prepare"]
    monkeypatch.setitem(prepare.__globals__, "LlamaCppTokenizer", lambda _: SimpleNamespace(tokenizer=Backend()))
    monkeypatch.setitem(
        prepare.__globals__, "Dataloader", lambda *a, **k: SimpleNamespace(iter_samples=lambda _: [(request(), record)])
    )
    args = SimpleNamespace(
        model="fake",
        dataset_dir=Path("/unused"),
        n_ctx=1800,
        max_tokens=192,
        compression_tokens=4096,
        compressor="ci_triage.compression.compressors.positive_rule_compressor:PositiveRuleCompressor",
        compressor_kwargs="{}",
        allow_partial_evidence=False,
    )
    examples, audit = prepare(args)
    assert len(examples) == audit["included"] == 1
    example = examples[0]
    expected_prompt = prompt_tokens(Backend(), "2 error TS2322: bad type")
    n = len(expected_prompt)
    assert example["input_ids"][:n] == expected_prompt
    assert example["labels"][:n] == [-100] * n
    assert example["labels"][n:] == example["input_ids"][n:]
    completion = bytes(example["labels"][n:]).decode()
    assert completion.endswith("<|im_end|>")
    assert "confidence" not in completion
    assert n + args.max_tokens <= args.n_ctx


@pytest.mark.parametrize("keep_intermediates", [False, True])
def test_export_produces_symmetric_comparison(tmp_path, monkeypatch, keep_intermediates):
    export = EXPORT["export"]
    base, adapter, checkout = [tmp_path / name for name in ("base", "adapter", "llama.cpp")]
    for path in (
        base / "config.json",
        adapter / "adapter_config.json",
        checkout / "convert_hf_to_gguf.py",
        checkout / "build/bin/llama-quantize",
    ):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{}")

    def save_pair(base_path, adapter_path, base_dest, tuned_dest):
        assert base_path == base and adapter_path == adapter
        base_dest.mkdir()
        tuned_dest.mkdir()

    monkeypatch.setitem(export.__globals__, "save_base_and_tuned", save_pair)
    verified = []
    monkeypatch.setitem(export.__globals__, "verify_gguf_pair", lambda *args: verified.append(args))
    calls = []

    def run(command, *, check):
        assert check
        calls.append(command)
        target = Path(command[command.index("--outfile") + 1]) if "--outfile" in command else Path(command[2])
        target.write_bytes(b"GGUF-test-placeholder")

    monkeypatch.setattr(export.__globals__["subprocess"], "run", run)
    args = SimpleNamespace(
        hf_model=str(base),
        adapter=adapter,
        llama_cpp_dir=checkout,
        output_dir=tmp_path / "export",
        quantization="Q4_K_M",
        n_ctx=4096,
        max_tokens=192,
        n_threads=8,
        compression_tokens=4096,
        compressor="ci_triage.compression.compressors.positive_rule_compressor:PositiveRuleCompressor",
        compressor_kwargs="{}",
        keep_intermediates=keep_intermediates,
    )
    models = export(args)
    assert len(calls) == 4
    assert calls[2][-1] == calls[3][-1] == "Q4_K_M"
    assert "base-hf" in calls[0][2] and "merged-hf" in calls[1][2]
    assert len(verified) == 2
    assert verified[0][0].name == "base-F16.gguf"
    assert verified[1][0] == models["base"]
    assert (args.output_dir / "base-F16.gguf").exists() == keep_intermediates
    assert (args.output_dir / "merged-hf").exists() == keep_intermediates
    suite = Suite.read(args.output_dir / "comparison.toml")
    assert len(suite.experiments()) == 2
    a, b = [dict(s.config.diagnoser.kwargs) for s in suite.experiments()]
    assert Path(a.pop("model_name")) == models["base"]
    assert Path(b.pop("model_name")) == models["tuned"]
    assert a == b
    configs = [load_pipeline_config(args.output_dir / f"{name}-pipeline.toml") for name in ("base", "tuned")]
    assert configs[0].tokenizer == configs[1].tokenizer
    assert configs[0].tokenizer.kwargs == {"model_name": str(models["base"])}
    assert configs[1].diagnoser.kwargs["model_name"] == str(models["tuned"])
    assert all(isinstance(p, str) for p in suite.pipelines)
    with pytest.raises(FileExistsError):
        export(args)


def test_failed_conversion_stops_export(tmp_path, monkeypatch):
    import subprocess

    export = EXPORT["export"]
    base, adapter, checkout = [tmp_path / name for name in ("base", "adapter", "llama.cpp")]
    for path in (
        base / "config.json",
        adapter / "adapter_config.json",
        checkout / "convert_hf_to_gguf.py",
        checkout / "build/bin/llama-quantize",
    ):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{}")
    monkeypatch.setitem(export.__globals__, "save_base_and_tuned", lambda *a: None)

    def fail(command, **kwargs):
        raise subprocess.CalledProcessError(1, command)

    monkeypatch.setattr(export.__globals__["subprocess"], "run", fail)
    args = SimpleNamespace(
        hf_model=str(base),
        adapter=adapter,
        llama_cpp_dir=checkout,
        output_dir=tmp_path / "out",
        quantization="Q4_K_M",
        n_ctx=4096,
        max_tokens=192,
        n_threads=8,
        compression_tokens=4096,
        compressor_kwargs="{}",
        compressor="positive-rules",
    )
    with pytest.raises(subprocess.CalledProcessError):
        export(args)
    assert not (args.output_dir / "comparison.toml").exists()


def test_fixed_prompt_tokens_and_budget_are_reused(diagnoser, monkeypatch):
    seen = []
    original = diagnoser.model.tokenize

    def tokenize(text, **kwargs):
        seen.append(text)
        return original(text, **kwargs)

    monkeypatch.setattr(diagnoser.model, "tokenize", tokenize)
    diagnoser.compression_settings(object(), 4096)
    diagnoser._prompt_tokens("first")
    diagnoser.compression_settings(object(), 4096)
    diagnoser._prompt_tokens("second")
    assert seen == [b"first", b"second"]
