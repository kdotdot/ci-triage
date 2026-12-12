import io
import json
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from threading import Lock, Thread
from time import sleep

import pytest

from ci_triage import api, cli
from ci_triage.configuration import load_pipeline
from ci_triage.configuration.factory import close_components
from ci_triage.contracts import TriageRequest
from ci_triage.models import Diagnosis


def test_cli_default_stdin_and_camelcase(backend, request_payload, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(request_payload)))
    assert cli.main([]) == 0
    output = capsys.readouterr()
    result = json.loads(output.out)
    assert result["cause"] == "type" and "latencyMs" in result and "latency_ms" not in result
    assert result["model"]["name"] == "rule-based"
    assert result["evidence"] == [{"line": 2, "text": "error TS2322: bad type"}]
    assert all(model.closed for model in backend.instances)


def test_cli_selection_and_errors(backend, request_payload, tmp_path, capsys):
    request_path = tmp_path / "request.json"
    request_path.write_text(json.dumps(request_payload))
    assert cli.main([str(request_path), "--pipeline", "qwen3-tuned"]) == 0
    assert json.loads(capsys.readouterr().out)["model"]["name"] == "qwen3-1.7b-tuned"
    assert cli.main([str(request_path), "--pipeline", "missing"]) == 2
    output = capsys.readouterr()
    assert not output.out and "Unknown pipeline" in output.err
    request_path.write_text("{}")
    assert cli.main([str(request_path)]) == 2
    assert not capsys.readouterr().out


def test_cli_listing_needs_no_models(capsys):
    assert cli.main(["--list-pipelines"]) == 0
    assert "positive-rules" in capsys.readouterr().out


def post(server, payload, path="/v1/triage"):
    connection = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
    try:
        connection.request("POST", path, json.dumps(payload), {"Content-Type": "application/json"})
        response = connection.getresponse()
        return response.status, json.loads(response.read())
    finally:
        connection.close()


def start_server(monkeypatch, pipeline_name=None):
    # Bind only an ephemeral loopback socket. Inference uses the fake backend.
    server = api.TriageServer(("127.0.0.1", 0), pipeline_name)
    thread = Thread(target=server.serve_forever)
    thread.start()
    return server, thread


def stop_server(server, thread):
    server.shutdown()
    thread.join(timeout=5)
    server.server_close()


def test_http_initializes_once_and_reuses_pipeline(backend, request_payload, monkeypatch):
    monkeypatch.setenv("CI_TRIAGE_PIPELINE", "qwen3-tuned")
    builds = []

    def build(name):
        builds.append(name)
        return load_pipeline(name)

    monkeypatch.setattr(api, "load_pipeline", build)
    server, thread = start_server(monkeypatch)
    try:
        for _ in range(2):
            status, result = post(server, request_payload)
            assert status == 200 and result["model"]["name"] == "qwen3-1.7b-tuned"
            assert "latencyMs" in result
        assert builds == ["qwen3-tuned"] and len(backend.instances) == 1
        assert post(server, {**request_payload, "pipeline": "qwen3-base"})[0] == 400
        assert post(server, request_payload, "/other")[0] == 404
    finally:
        stop_server(server, thread)
    assert all(model.closed for model in backend.instances)


def test_http_default_and_serialized_execution_and_fail_open(backend, request_payload, monkeypatch):
    monkeypatch.delenv("CI_TRIAGE_PIPELINE", raising=False)
    server, thread = start_server(monkeypatch)
    active = 0
    peak = 0
    counter_lock = Lock()
    original = server.pipeline.run

    def run(request):
        nonlocal active, peak
        with counter_lock:
            active += 1
            peak = max(active, peak)
        try:
            sleep(0.02)
            return original(request)
        finally:
            with counter_lock:
                active -= 1

    server.pipeline.run = run
    try:
        with ThreadPoolExecutor(max_workers=3) as executor:
            results = list(executor.map(lambda _: post(server, request_payload), range(3)))
        assert peak == 1
        assert all(status == 200 and result["model"]["name"] == "rule-based" for status, result in results)

        def fail(request):
            raise RuntimeError("test backend failure")

        server.pipeline.run = fail
        status, result = post(server, request_payload)
        assert status == 200 and result["action"] == "escalate" and result["evidence"] == []
    finally:
        stop_server(server, thread)


def test_http_invalid_configuration_fails_before_bind(monkeypatch):
    monkeypatch.setenv("CI_TRIAGE_PIPELINE", "missing")

    def bind(*args):
        pytest.fail("Server must not bind before valid initialization")

    monkeypatch.setattr(api.ThreadingHTTPServer, "server_bind", bind)
    with pytest.raises(ValueError, match="Unknown pipeline"):
        api.TriageServer(("127.0.0.1", 0))


def test_registered_policy_preserves_retry_guard(backend, request_payload):
    pipeline = load_pipeline("positive-rules")
    try:
        pipeline.classifier.classify = lambda _: Diagnosis(
            cause="flaky",
            confidence=0.99,
            evidence_lines=[2],
            root_cause="Confirmed intermittent test",
        )
        request = TriageRequest.model_validate(request_payload)
        assert pipeline.run(request).action == "retry"
        request = TriageRequest.model_validate(
            {
                **request_payload,
                "previousAttempts": [{"headSha": "sha", "cause": "flaky", "action": "retry"}],
            }
        )
        assert pipeline.run(request).action == "escalate"
    finally:
        close_components(pipeline)
