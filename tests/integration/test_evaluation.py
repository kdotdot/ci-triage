import json
import sys
from pathlib import Path

import pytest

from ci_triage.loader import Dataloader
from ci_triage.models import Split
from evaluation.config import ConfiguredPipeline, Suite
from evaluation.report import regenerate
from evaluation.runner import evaluate_suite, main
from evaluation.storage import canonical, digest, read_predictions


@pytest.fixture
def dataset(tmp_path: Path, monkeypatch) -> Path:
    # Keep automatic reference discovery isolated from the user's saved runs.
    config = tmp_path / "configs/production.toml"
    config.parent.mkdir()
    config.write_bytes(CONFIG.read_bytes())
    monkeypatch.setattr(sys.modules[__name__], "CONFIG", config)
    root = tmp_path / "renamed-snapshot"
    for subdir in ("logs", "annotations", "splits"):
        (root / subdir).mkdir(parents=True)
    for split, count in (("train", 8), ("eval", 1)):
        rows = []
        for i in range(count):
            sid = f"{split}-{i}"
            cause = "type" if i % 2 == 0 else "build"
            diagnostic = "error TS2322: incompatible types" if cause == "type" else "npm ERR! code ERESOLVE"
            (root / "logs" / f"{sid}.txt").write_bytes(f"setup\r\n{diagnostic}\r\n".encode())
            record = {
                "schemaVersion": "1.0",
                "sampleId": sid,
                "annotation": {
                    "cause": cause,
                    "action": "escalate",
                    "rootCause": diagnostic,
                    "evidenceLines": [2],
                },
                "createdAt": "2026-12-11T00:00:00Z",
                "modelName": None,
                "promptVersion": None,
                "reviewStatus": "verified",
            }
            (root / "annotations" / f"{sid}.json").write_text(json.dumps(record))
            rows.append(
                {
                    "id": sid,
                    "repo": "owner/repo",
                    "ciProvider": "github-actions",
                    "headSha": sid,
                    "jobName": "check",
                    "rawPath": f"failed_gh_ci/logs/{sid}.txt",
                    "annotationPath": f"failed_gh_ci/annotations/{sid}.json",
                    "familyId": f"family-{sid}",
                }
            )
        (root / "splits" / f"{split}_manifest.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
    return root


CONFIG = Path(__file__).resolve().parents[2] / "evaluation/configs/production.toml"


def run_suite(dataset, output, **kwargs):
    return evaluate_suite(
        Suite.read(CONFIG),
        loader=Dataloader(dataset, assume_first_triage=True),
        split=Split.TRAIN,
        output=output,
        config_path=CONFIG,
        progress=False,
        **kwargs,
    )


def headline(rows):
    return [r for r in rows if r["group"] == "all"]


def test_production_and_reproducibility(backend, dataset, tmp_path):
    first, second = tmp_path / "first", tmp_path / "second"
    results = headline(run_suite(dataset, first))
    assert [row["experiment"] for row in results] == [spec.name for spec in Suite.read(CONFIG).experiments()]
    assert all(r["samples"] == 8 and r["failed"] == 0 for r in results)
    assert all(r["token_reduction"] is not None and r["peak_rss_bytes"] > 0 for r in results)
    run_suite(dataset, second)
    a, b = [json.loads((p / "run.json").read_text()) for p in (first, second)]
    assert a["status"] == "completed"
    assert a["dataset_fingerprint"] == b["dataset_fingerprint"]
    assert a["resume_signature"] == b["resume_signature"]
    for path in first.glob("*/*/predictions.jsonl"):
        left, right = read_predictions(path), read_predictions(second / path.relative_to(first))

        def stable(rows):
            return [{k: v for k, v in r.items() if not k.endswith("_ms") and k != "session_id"} for r in rows]

        assert stable(left) == stable(right)
    metrics = json.loads((first / "end_to_end/positive-rules/metrics.json").read_text())
    assert metrics["all"]["diagnosis"]["accuracy"] == 1
    assert metrics["all"]["compression"]["evidence_recall"] == 1
    assert metrics["human_reviewed"]["samples"] == 8
    assert {"compression_ms", "diagnosis_ms", "decision_ms"} <= metrics["all"]["phase_ms"].keys()
    assert all(model.closed for model in backend.instances)
    with pytest.raises(FileExistsError):
        run_suite(dataset, first)


def test_selection_filters_before_loading(dataset, backend, tmp_path):
    (dataset / "logs/train-1.txt").unlink()
    results = headline(run_suite(dataset, tmp_path / "subset", sample_ids=["train-0"], experiments=["positive-rules"]))
    assert len(results) == 1 and results[0]["samples"] == 1
    with pytest.raises(ValueError, match="not present"):
        run_suite(dataset, tmp_path / "wrong", sample_ids=["eval-0"])
    with pytest.raises(ValueError, match="unique"):
        run_suite(dataset, tmp_path / "duplicate", sample_ids=["train-0", "train-0"])
    with pytest.raises(ValueError, match="Unknown experiments"):
        run_suite(dataset, tmp_path / "unknown", experiments=["missing"])
    with pytest.raises(ValueError, match="Empty experiment"):
        run_suite(dataset, tmp_path / "empty", experiments=[])


def test_history_is_snapshotted_once(backend, dataset, tmp_path):
    visits = {}

    def history(sid):
        visits[sid] = visits.get(sid, 0) + 1
        assert visits[sid] == 1
        return []

    evaluate_suite(
        Suite.read(CONFIG),
        loader=Dataloader(dataset, history_provider=history),
        split=Split.TRAIN,
        output=tmp_path / "snapshot",
        config_path=CONFIG,
        sample_ids=["train-0"],
        progress=False,
    )
    assert visits == {"train-0": 1}


def test_interruption_resume_and_completed_run_needs_no_models(backend, dataset, tmp_path, monkeypatch):
    output = tmp_path / "resume"
    original_build = ConfiguredPipeline.build
    calls = []

    def build(spec):
        pipeline = original_build(spec)
        original_run = pipeline.run

        def run(request, **kwargs):
            if len(calls) == 3:
                raise KeyboardInterrupt()
            calls.append(request.head_sha)
            return original_run(request, **kwargs)

        pipeline.run = run
        return pipeline

    monkeypatch.setattr(ConfiguredPipeline, "build", build)
    with pytest.raises(KeyboardInterrupt):
        run_suite(dataset, output, experiments=["positive-rules"])
    predictions = output / "end_to_end/positive-rules/predictions.jsonl"
    original_rows = read_predictions(predictions)
    assert len(original_rows) == 3
    assert all(model.closed for model in backend.instances)
    assert json.loads((output / "run.json").read_text())["status"] == "interrupted"
    partial = headline(regenerate(output))[0]
    assert partial["complete"] is False and partial["empirical_retry_constraint_met"] is None
    # Simulate a process killed halfway through a final JSONL write.
    with predictions.open("ab") as file:
        file.write(b'{"incomplete":')
    resumed_calls = []

    def resumed_build(spec):
        pipeline = original_build(spec)
        original_run = pipeline.run

        def run(request, **kwargs):
            resumed_calls.append(request.head_sha)
            return original_run(request, **kwargs)

        pipeline.run = run
        return pipeline

    monkeypatch.setattr(ConfiguredPipeline, "build", resumed_build)
    result = headline(run_suite(dataset, output, experiments=["positive-rules"], resume=True))[0]
    assert resumed_calls == [f"train-{i}" for i in range(3, 8)]
    assert read_predictions(predictions)[:3] == original_rows
    assert result["samples"] == 8 and result["timing_sessions"] == 2
    monkeypatch.setattr(ConfiguredPipeline, "build", lambda _: pytest.fail("Must not build completed pipelines"))
    run_suite(dataset, output, experiments=["positive-rules"], resume=True)
    assert len(read_predictions(predictions)) == 8


@pytest.mark.parametrize("change", ["log", "annotation", "model", "history", "config"])
def test_resume_rejects_changed_inputs(backend, dataset, tmp_path, change):
    output = tmp_path / "resume"
    run_suite(dataset, output, experiments=["positive-rules"])
    kwargs = {}
    if change == "log":
        (dataset / "logs/train-0.txt").write_text("changed\nlog")
    elif change == "annotation":
        path = dataset / "annotations/train-0.json"
        data = json.loads(path.read_text())
        data["annotation"]["cause"] = "test"
        path.write_text(json.dumps(data))
    elif change == "model":
        (backend.model_dir / "models-v1.0.0/Qwen3-0.6b-base-Q4_K_M.gguf").write_bytes(b"changed model")
    elif change == "history":
        kwargs["loader"] = Dataloader(
            dataset, history_provider=lambda sid: [{"headSha": sid, "cause": "flaky", "action": "retry"}]
        )
    suite = Suite.read(CONFIG)
    if change == "config":
        suite.seed += 1
    with pytest.raises(ValueError, match="Cannot resume"):
        evaluate_suite(
            suite,
            loader=kwargs.get("loader", Dataloader(dataset, assume_first_triage=True)),
            split=Split.TRAIN,
            output=output,
            config_path=CONFIG,
            experiments=["positive-rules"],
            resume=True,
            progress=False,
        )


def test_errors_preserved_and_cli_nonzero(backend, dataset, tmp_path, monkeypatch):
    original = ConfiguredPipeline.build

    def build(spec):
        pipeline = original(spec)

        def fail(*args, **kwargs):
            raise RuntimeError("Intentional failure")

        pipeline.run = fail
        return pipeline

    monkeypatch.setattr(ConfiguredPipeline, "build", build)
    rows = headline(run_suite(dataset, tmp_path / "errors", experiments=["positive-rules"]))
    assert rows[0]["failed"] == 8 and rows[0]["cost_min_per_100_eur"] is None
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "runner",
            "--config",
            str(CONFIG),
            "--dataset-dir",
            str(dataset),
            "--output",
            str(tmp_path / "cli"),
            "--split",
            "train",
            "--experiment",
            "positive-rules",
            "--assume-first-triage",
            "--no-progress",
        ],
    )
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 2


def test_report_recomputes_cost_without_models_or_dataset(backend, dataset, tmp_path, monkeypatch):
    from ci_triage.diagnosis.rule_based_diagnoser import RuleBasedDiagnoser
    from ci_triage.models import Diagnosis

    monkeypatch.setattr(
        RuleBasedDiagnoser,
        "classify",
        lambda *_: Diagnosis(
            cause="lint",
            confidence=1.0,
            evidence_lines=[2],
            root_cause="Formatting",
        ),
    )
    path = dataset / "logs/train-0.txt"
    path.write_text("setup\nsrc/file.ts:1:1: error: Replace `x` with `y` prettier/prettier\n")
    output = tmp_path / "report"
    run_suite(dataset, output, experiments=["positive-rules"], sample_ids=["train-0"])
    prediction_path = output / "end_to_end/positive-rules/predictions.jsonl"
    rows = read_predictions(prediction_path)
    assert rows[0]["predicted_action"] == "local-fix"
    saved = prediction_path.read_bytes()
    path.unlink()
    monkeypatch.setattr(ConfiguredPipeline, "build", lambda _: pytest.fail("Report must not load models"))
    report = headline(regenerate(output, local_fix_success_rate=0.8))[0]
    assert report["cost_min_per_100_eur"] == 15
    assert report["cost_max_per_100_eur"] == pytest.approx(115)
    assert report["cost_scenario_per_100_eur"] == pytest.approx(35)
    assert prediction_path.read_bytes() == saved


def test_frontier_reference_paired_subset_and_request_hash(backend, dataset, tmp_path):
    request, _ = Dataloader(dataset, assume_first_triage=True).load_sample("train-0", Split.TRAIN)
    reference = tmp_path / "frontier.json"
    payload = {
        "model": {"name": "teacher", "version": "1"},
        "prompt_version": "v1",
        "samples": [
            {
                "sampleId": "train-0",
                "request_sha256": digest(canonical(request.model_dump(mode="json", by_alias=True)).encode()),
                "result": {
                    "cause": "type",
                    "action": "escalate",
                    "confidence": 1,
                    "evidence": [{"line": 2, "text": "error TS2322: incompatible types"}],
                    "summary": "type error",
                    "latencyMs": 123,
                    "model": {"name": "teacher", "version": "1"},
                },
            }
        ],
    }
    reference.write_text(json.dumps(payload))
    suite = Suite(pipelines=["positive-rules"], frontier_reference=reference)

    def run(output):
        return evaluate_suite(
            suite,
            loader=Dataloader(dataset, assume_first_triage=True),
            split=Split.TRAIN,
            output=output,
            config_path=CONFIG,
            progress=False,
        )

    rows = run(tmp_path / "reference")
    frontier = next(r for r in rows if r["experiment"] == "frontier" and r["group"] == "all")
    local = next(r for r in rows if r["group"] == "frontier_subset")
    assert frontier["samples"] == local["samples"] == 1
    assert frontier["accuracy"] == local["accuracy"] == 1
    assert frontier["p95_ms"] is None and frontier["peak_rss_bytes"] is None
    payload["samples"][0]["request_sha256"] = "0" * 64
    reference.write_text(json.dumps(payload))
    with pytest.raises(ValueError, match="hash mismatch"):
        run(tmp_path / "bad-reference")


def test_corrupt_prediction_rejected_without_rerunning(backend, dataset, tmp_path, monkeypatch):
    output = tmp_path / "corrupt"
    run_suite(dataset, output, experiments=["positive-rules"])
    path = output / "end_to_end/positive-rules/predictions.jsonl"
    lines = path.read_text().splitlines()
    row = json.loads(lines[0])
    row["predicted_cause"] = "flaky"
    lines[0] = json.dumps(row)
    path.write_text("\n".join(lines) + "\n")
    monkeypatch.setattr(ConfiguredPipeline, "build", lambda _: pytest.fail("Corrupt data must fail before inference"))
    with pytest.raises(ValueError, match="checksum"):
        run_suite(dataset, output, experiments=["positive-rules"], resume=True)
    with pytest.raises(ValueError, match="checksum"):
        regenerate(output)


def test_report_and_resume_reject_concurrent_writer(backend, dataset, tmp_path):
    import fcntl

    output = tmp_path / "locked"
    run_suite(dataset, output, experiments=["positive-rules"])
    with (output / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(ValueError, match="Another evaluation"):
            regenerate(output)
        with pytest.raises(ValueError, match="Another evaluation"):
            run_suite(dataset, output, experiments=["positive-rules"], resume=True)


@pytest.fixture
def frontier_cli(dataset, tmp_path, monkeypatch):
    from evaluation.frontier import main as generate

    def run(*extra):
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "frontier",
                "--config",
                str(CONFIG),
                "--dataset-dir",
                str(dataset),
                "--split",
                "train",
                "--frontier-dir",
                str(tmp_path / "references"),
                "--limit",
                "2",
                "--no-progress",
                "--assume-first-triage",
                *extra,
            ],
        )
        generate()

    return run


def test_frontier_dry_run_offline(backend, frontier_cli, tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setattr("requests.Session", lambda: pytest.fail("No network client in dry run"))
    for args in ([], ["--dry-run"]):
        frontier_cli(*args)
        report = json.loads(capsys.readouterr().out)
        assert report["dry_run"]
        assert len(report["variants"]) == 3
        assert all(v["samples"] == 2 and v["log_tokens"] > 0 for v in report["variants"].values())
    assert not (tmp_path / "references").exists()
    assert all(model.closed and model.kwargs["vocab_only"] for model in backend.instances)


@pytest.fixture
def simulated_api(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock

    mock = Mock()
    monkeypatch.setenv("OPENROUTER_API_KEY", "fake")
    monkeypatch.setattr("requests.Session.post", mock)

    def answer(cause="type", lines=(2,), tokens=10, cost=0.1, status=200, action="escalate"):
        content = json.dumps(
            {
                "cause": cause,
                "action": action,
                "confidence": 0.9,
                "evidenceLines": list(lines),
                "summary": "Diagnostic",
            }
        )
        return SimpleNamespace(
            status_code=status,
            json=lambda: {
                "model": "fake-model",
                "provider": "fake-provider",
                "choices": [{"finish_reason": "stop", "message": {"content": content}}],
                "usage": {"cost": cost, "prompt_tokens": tokens, "completion_tokens": 2},
            },
        )

    return mock, answer


def test_frontier_generation_resume_and_offline_scoring(
    backend, dataset, frontier_cli, simulated_api, tmp_path, monkeypatch
):
    mock, answer = simulated_api
    directory = tmp_path / "references"
    original = "2026-01-01T10:00:00Z error TS2322: bad type"
    (dataset / "logs/train-0.txt").write_text(f"<think>setup\n{original}\n")
    mock.side_effect = [
        answer(),
        answer(status=429),
        answer(cause="lint", tokens=3, cost=0.03),
        answer(tokens=4, cost=0.05, action="retry"),
        answer(cause="build"),
        answer(lines=(99,)),
        answer(cause="build", cost=None),
    ]
    with pytest.raises(RuntimeError, match="429"):
        frontier_cli("--send")
    assert len(read_predictions(directory / "predictions.jsonl")) == 1
    with pytest.raises(ValueError, match="Incomplete"):
        run_suite(dataset, tmp_path / "partial", frontier_dir=directory, frontier_only=True)
    with pytest.raises(ValueError, match="settings changed"):
        frontier_cli("--send", "--model", "different")
    for _ in range(2):
        with pytest.raises(SystemExit) as exc:
            frontier_cli("--send")
        assert exc.value.code == 2
        assert mock.call_count == 7
    calls = [call.kwargs["json"] for call in mock.call_args_list]
    request, _ = Dataloader(dataset, assume_first_triage=True).load_sample("train-0", Split.TRAIN)
    expected = request.model_dump(mode="json", by_alias=True)
    for i, body in enumerate(calls[:4]):
        assert body["messages"][0] == calls[0]["messages"][0]
        content = body["messages"][1]["content"]
        assert "<think>" not in content
        expected["log"] = "1 <think>setup\n2 " + (original if not i else "error TS2322: bad type")
        assert json.loads(content) == expected
    assert all(instance.closed for instance in backend.instances)
    monkeypatch.setattr("requests.Session", lambda: pytest.fail("Offline evaluation"))
    monkeypatch.setattr("llama_cpp.Llama", lambda **_: pytest.fail("Offline import loaded a model"))
    output = tmp_path / "output"
    results = run_suite(dataset, output, frontier_dir=directory, frontier_only=True)
    assert regenerate(output) == results
    control, base, positive = headline(results)
    assert control["samples"] == control["successful"] == 2
    assert base["failed"] == 1 and base["api_credits"] == pytest.approx(0.13)
    assert positive["api_credits"] is None and positive["api_credits_known"] == 1
    assert control["p95_ms"] is None and control["remote_p95_ms"] is not None
    saved = read_predictions(output / "end_to_end/positive-frontier/predictions.jsonl")
    assert saved[0]["eligibility_violation"]
    assert saved[0]["evidence"] == [{"line": 2, "text": original}]
    paired = json.loads((output / "frontier_comparison.json").read_text())
    assert (output / "frontier_comparison.csv").is_file()
    assert paired[0]["paired"] == paired[1]["paired"] == 1
    assert paired[0]["excluded"] == 1 and paired[0]["correct_to_incorrect"] == 1
    assert paired[0]["delta_accuracy"] == -1 and paired[0]["prompt_tokens_saved"] == 7
    assert paired[1]["api_credits_saved"] == pytest.approx(0.05)
    assert paired[1]["action_agreement"] == 0
    (dataset / "logs/train-0.txt").write_text("different\ninput\n")
    with pytest.raises(ValueError, match="hash mismatch"):
        run_suite(dataset, tmp_path / "changed", frontier_dir=directory, frontier_only=True)


def test_frontier_limit_preserves_identity_and_reports_exclusions(
    backend, dataset, frontier_cli, simulated_api, tmp_path
):
    mock, answer = simulated_api
    (dataset / "logs/train-0.txt").write_text("2026-01-01T10:00:00Z setup\nerror\n")
    mock.return_value = answer()
    with pytest.raises(SystemExit) as exc:
        frontier_cli("--send", "--limit", "1", "--max-log-tokens", "20")
    assert exc.value.code == 2 and mock.call_count == 2
    output = tmp_path / "output"
    results = run_suite(dataset, output, frontier_dir=tmp_path / "references", experiments=["positive-rules"])
    local, identity, base, positive = headline(results)
    assert local["samples"] == 8 and identity["failed"] == 1
    assert base["successful"] == positive["successful"] == 1
    paired = json.loads((output / "frontier_comparison.json").read_text())
    assert paired[0]["paired"] == 0 and paired[0]["delta_accuracy"] is None


def test_frontier_discovery_history_and_remote_failures(
    backend, dataset, frontier_cli, simulated_api, tmp_path, monkeypatch
):
    from types import SimpleNamespace

    from requests import Timeout

    mock, answer = simulated_api
    response = answer()
    different = SimpleNamespace(status_code=200, json=lambda: {**response.json(), "model": "other-model"})
    mock.side_effect = [
        answer(),
        answer(),
        different,
        Timeout(),
        SimpleNamespace(status_code=400, json=lambda: {"error": {"message": "context length"}}),
        answer(status=413),
    ]
    default = tmp_path / "references/train"
    with pytest.raises(SystemExit) as exc:
        frontier_cli("--send", "--frontier-dir", str(default))
    assert exc.value.code == 2 and mock.call_count == 6
    rows = read_predictions(default / "predictions.jsonl")
    assert [r["error_type"] for r in rows[-3:]] == ["Timeout", "context_limit", "context_limit"]
    output = tmp_path / "auto"
    results = run_suite(dataset, output, frontier_only=True)
    assert all(r["failed"] == 1 for r in headline(results))
    paired = json.loads((output / "frontier_comparison.json").read_text())
    assert paired[0]["model_mismatches"] == 1 and paired[0]["paired"] == 0
    local = run_suite(dataset, tmp_path / "local", experiments=["positive-rules"], no_frontier=True)
    assert len(headline(local)) == 1
    with pytest.raises(ValueError, match="hash mismatch"):
        evaluate_suite(
            Suite.read(CONFIG),
            config_path=CONFIG,
            split=Split.TRAIN,
            frontier_only=True,
            loader=Dataloader(
                dataset, history_provider=lambda sid: [{"headSha": sid, "cause": "infra", "action": "retry"}]
            ),
            output=tmp_path / "different-history",
        )
