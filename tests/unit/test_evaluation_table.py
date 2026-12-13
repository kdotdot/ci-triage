import json

import pytest

from evaluation.storage import append_prediction
from evaluation.table import COLUMNS, action_cost, main, markdown, run_rows


@pytest.mark.parametrize(
    "cause,expected,action,cost",
    [
        ("lint", "local-fix", "local-fix", 0.15),
        ("lint", "escalate", "local-fix", 1.15),
        ("type", "local-fix", "local-fix", 1.15),
        ("test", "escalate", "retry", 3.15),
        ("type", "escalate", "retry", 3.15),
        ("build", "escalate", "retry", 3.15),
        ("flaky", "retry", "retry", 0.15),
        ("infra", "escalate", "retry", 0.15),
        ("lint", "local-fix", "escalate", 1.20),
        ("unknown", "escalate", "needs-human", 4.0),
    ],
)
def test_cost_uses_reference_cause_and_action(cause, expected, action, cost):
    assert action_cost({"expected_cause": cause, "expected_action": expected, "predicted_action": action}) == cost


@pytest.fixture
def saved_run(tmp_path):
    def create(name="local", kind="local", errors_only=False):
        root = tmp_path / name
        folder = root / "end_to_end" / "pipeline"
        folder.mkdir(parents=True)
        (root / "run.json").write_text(
            json.dumps(
                {
                    "schema_version": 3,
                    "split": "eval",
                    "experiments": ["pipeline"],
                }
            )
        )
        (folder / "experiment.json").write_text(
            json.dumps(
                {
                    "kind": kind,
                    "peak_rss_bytes": 3_000_000_000 if kind == "local" else None,
                }
            )
        )
        with (folder / "predictions.jsonl").open("w") as stream:
            if not errors_only:
                for i, cause, expected, action, processed in [
                    (1, "lint", "local-fix", "local-fix", 10),
                    (3, "build", "escalate", "retry", 50),
                ]:
                    append_prediction(
                        stream,
                        {
                            "status": "ok",
                            "sampleId": str(i),
                            "expected_cause": cause,
                            "predicted_cause": cause,
                            "expected_action": expected,
                            "predicted_action": action,
                            "expected_evidence": [1],
                            "predicted_evidence": [1],
                            "selected_lines": [i],
                            "latency_ms": i if kind == "local" else None,
                            **({"remote_ms": i * 10} if kind == "frontier" else {}),
                            "compression": {
                                "raw_tokens": 100,
                                "processed_tokens": processed,
                                "token_reduction_rate": 1 - processed / 100,
                                "line_retention_rate": 0.5,
                                "character_reduction_rate": 0.5,
                                "within_budget": True,
                            },
                        },
                    )
            append_prediction(
                stream,
                {
                    "status": "error",
                    "sampleId": "error",
                    "error_type": "Timeout",
                    "expected_cause": "type",
                },
            )
        return root

    return create


def test_metrics_cost_and_denominators(saved_run):
    root = saved_run()
    before = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    (row,) = run_rows(root)
    assert tuple(row) == COLUMNS
    assert (row["intentadas"], row["válidas"], row["errores"]) == (3, 2, 1)
    assert row["reducción_tokens"] == pytest.approx(0.7)
    assert row["recall_evidencia"] == 0.5
    assert row["diagnosis_accuracy"] == 1
    assert row["diagnosis_macro_f1"] == pytest.approx(2 / 7)
    assert row["decision_accuracy"] == 0.5
    assert row["decision_macro_f1"] == 0.25
    assert row["coste_100"] == pytest.approx(165)
    assert row["pico_RSS_GB"] == 3
    assert row["p95_ms"] == pytest.approx(2.9)
    assert before == {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}


def test_combined_cli_uses_remote_latency_and_preserves_run_identity(saved_run, capsys):
    local, remote = saved_run(), saved_run("remote", "frontier")
    main([str(local), str(remote)])
    output = capsys.readouterr()
    assert not output.err
    table_lines = [line for line in output.out.splitlines() if line.startswith("|")]
    assert len(table_lines) == 4
    assert [part.strip() for part in table_lines[0].split("|")[1:-1]] == list(COLUMNS)
    assert "local/pipeline" in table_lines[2] and "remote/pipeline" in table_lines[3]
    assert "| — | 29.00 | 165.00 |" in table_lines[3]


def test_all_errors_have_undefined_metrics(saved_run):
    (row,) = run_rows(saved_run(errors_only=True))
    assert (row["intentadas"], row["válidas"], row["errores"]) == (1, 0, 1)
    for column in ("diagnosis_accuracy", "decision_macro_f1", "coste_100", "p95_ms", "reducción_tokens"):
        assert row[column] is None
    assert "—" in markdown([row])


def test_changed_prediction_is_rejected(saved_run):
    root = saved_run()
    path = root / "end_to_end/pipeline/predictions.jsonl"
    path.write_text(path.read_text().replace('"predicted_action":"retry"', '"predicted_action":"escalate"'))
    with pytest.raises(ValueError, match="checksum"):
        run_rows(root)


def test_missing_run_has_useful_cli_error(tmp_path, capsys):
    with pytest.raises(SystemExit) as exc:
        main([str(tmp_path)])
    assert exc.value.code == 2
    output = capsys.readouterr()
    assert not output.out and "run.json" in output.err


def test_markdown_escapes_experiment_names(saved_run):
    (row,) = run_rows(saved_run())
    row["experimento"] = "one|two\nthree"
    assert "one&#124;two three" in markdown([row])
