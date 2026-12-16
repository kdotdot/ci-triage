"""Exercise the real adapters, configuration, compression and decision pipeline."""

import io
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from threading import Lock, Thread
from time import sleep

import pytest

from ci_triage import api, cli
from ci_triage.configuration import list_pipeline_configs, load_pipeline
from ci_triage.contracts import TriageResult


@pytest.fixture
def server_factory(backend, monkeypatch):
    monkeypatch.delenv("CI_TRIAGE_PIPELINE", raising=False)
    servers = []

    def start(pipeline_name=None):
        server = api.TriageServer(("127.0.0.1", 0), pipeline_name)
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        servers.append((server, thread))
        thread.start()
        return server

    yield start
    for server, thread in reversed(servers):
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()
        assert not thread.is_alive()
    assert all(model.closed for model in backend.instances)


def post(server, payload, path="/v1/triage", content_type="application/json"):
    connection = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
    body = payload if isinstance(payload, (str, bytes)) else json.dumps(payload)
    try:
        connection.request("POST", path, body, {"Content-Type": content_type})
        response = connection.getresponse()
        raw = response.read()
        assert response.getheader("Content-Type") == "application/json; charset=utf-8"
        assert int(response.getheader("Content-Length")) == len(raw)
        return response.status, json.loads(raw)
    finally:
        connection.close()


@pytest.mark.parametrize("pipeline_name", list_pipeline_configs())
def test_cli_and_http_return_same_public_result(
    backend, request_payload, monkeypatch, capsys, server_factory, pipeline_name
):
    original = "2026-12-11T12:00:00Z \x1b[31merror TS2322: tipo inválido\x1b[0m"
    request_payload["log"] = f"setup\r\n{original}\r\n"
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(request_payload)))
    assert cli.main(["--pipeline", pipeline_name]) == 0
    output = capsys.readouterr()
    cli_result = json.loads(output.out)
    assert not output.err
    assert all(model.closed for model in backend.instances)

    server = server_factory(pipeline_name)
    status, http_result = post(server, request_payload)
    assert status == 200
    for result in (cli_result, http_result):
        validated = TriageResult.model_validate(result)
        assert validated.cause == "type" and validated.action == "escalate"
        assert result["evidence"] == [{"line": 2, "text": original}]
        assert result["latencyMs"] >= 0
        assert "latency_ms" not in result
    cli_result.pop("latencyMs")
    http_result.pop("latencyMs")
    assert cli_result == http_result


def test_cli_default_and_file_input(backend, request_payload, tmp_path, capsys):
    request_path = tmp_path / "request.json"
    request_path.write_text(json.dumps(request_payload))
    assert cli.main([str(request_path)]) == 0
    result = TriageResult.model_validate_json(capsys.readouterr().out)
    assert result.model.name == "rule-based"
    assert result.cause == "type"
    assert all(model.closed for model in backend.instances)


@pytest.mark.parametrize("body", ["{}", "not json", "[]"])
def test_cli_invalid_input_does_not_load_models(backend, body, monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdin", io.StringIO(body))
    assert cli.main([]) == 2
    output = capsys.readouterr()
    assert not output.out and "ci-triage:" in output.err
    assert not backend.instances


def test_cli_configuration_and_missing_file_errors(backend, request_payload, tmp_path, capsys):
    request_path = tmp_path / "request.json"
    assert cli.main([str(request_path)]) == 2
    assert not capsys.readouterr().out
    request_path.write_text(json.dumps(request_payload))
    assert cli.main([str(request_path), "--pipeline", "missing"]) == 2
    output = capsys.readouterr()
    assert not output.out and "Unknown pipeline" in output.err
    assert not backend.instances


@pytest.mark.parametrize(
    "args,body,code",
    [(["--list-pipelines"], "", 0), ([], "{}", 2)],
)
def test_cli_process_exit_and_streams(args, body, code):
    result = subprocess.run(
        [sys.executable, "-m", "ci_triage.cli", *args],
        input=body,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == code
    if code == 0:
        assert result.stdout.splitlines() == list_pipeline_configs()
        assert not result.stderr
    else:
        assert not result.stdout and "ci-triage:" in result.stderr


def test_http_initializes_once_and_reuses_pipeline(backend, request_payload, monkeypatch, server_factory):
    monkeypatch.setenv("CI_TRIAGE_PIPELINE", "qwen3-tuned-1-7")
    builds = []

    def build(name):
        builds.append(name)
        return load_pipeline(name)

    monkeypatch.setattr(api, "load_pipeline", build)
    server = server_factory()
    for _ in range(2):
        status, result = post(server, request_payload)
        assert status == 200 and result["model"]["name"] == "qwen3-1.7b-tuned"
    assert builds == ["qwen3-tuned-1-7"]
    assert len(backend.instances) == 1
    assert len(backend.instances[0].completions) == 2
    assert not backend.instances[0].closed


def test_http_explicit_config_overrides_environment(monkeypatch, server_factory, request_payload):
    monkeypatch.setenv("CI_TRIAGE_PIPELINE", "missing")
    server = server_factory("positive-rules")
    status, result = post(server, request_payload)
    assert status == 200 and result["model"]["name"] == "rule-based"


@pytest.mark.parametrize(
    "body,path,content_type,status",
    [
        ("{}", "/other", "application/json", 404),
        ("{}", "/v1/triage", "text/plain", 415),
        ("{", "/v1/triage", "application/json", 400),
        ("[]", "/v1/triage", "application/json", 400),
        ("{}", "/v1/triage", "application/json", 400),
        ("", "/v1/triage", "application/json", 400),
    ],
)
def test_http_rejects_bad_requests_then_remains_usable(
    server_factory, request_payload, body, path, content_type, status
):
    server = server_factory()
    actual, result = post(server, body, path, content_type)
    assert actual == status and "error" in result
    assert post(server, request_payload)[0] == 200


@pytest.mark.parametrize("change", ["history", "provider", "extra"])
def test_http_validates_contract(server_factory, request_payload, change):
    if change == "history":
        del request_payload["previousAttempts"]
    elif change == "provider":
        request_payload["ciProvider"] = "gitlab"
    else:
        request_payload["pipeline"] = "qwen3-base-1-7"
    status, result = post(server_factory(), request_payload)
    assert status == 400 and result == {"error": "Invalid TriageRequest JSON"}


@pytest.mark.parametrize(
    "headers",
    [
        [],
        [("Content-Length", "-1")],
        [("Content-Length", "abc")],
        [("Content-Length", "2"), ("Content-Length", "2")],
        [("Transfer-Encoding", "chunked")],
    ],
)
def test_http_rejects_unsupported_framing(server_factory, headers):
    server = server_factory()
    connection = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
    try:
        connection.putrequest("POST", "/v1/triage")
        connection.putheader("Content-Type", "application/json")
        for name, value in headers:
            connection.putheader(name, value)
        connection.endheaders()
        response = connection.getresponse()
        assert response.status == 400
        assert "error" in json.loads(response.read())
    finally:
        connection.close()


def test_http_serializes_pipeline_execution(server_factory, request_payload):
    server = server_factory()
    active = peak = 0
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
    with ThreadPoolExecutor(max_workers=3) as executor:
        results = list(executor.map(lambda _: post(server, request_payload), range(3)))
    assert peak == 1
    assert all(status == 200 and result["cause"] == "type" for status, result in results)


def test_http_backend_failure_escalates_and_next_request_recovers(server_factory, request_payload):
    server = server_factory()
    original = server.pipeline.classifier.classify

    def fail(_):
        raise RuntimeError("test backend failure")

    server.pipeline.classifier.classify = fail
    status, result = post(server, request_payload)
    assert status == 200
    validated = TriageResult.model_validate(result)
    assert validated.cause == "unknown" and validated.action == "escalate"
    assert validated.confidence == 0 and validated.evidence == []
    server.pipeline.classifier.classify = original
    assert post(server, request_payload)[1]["cause"] == "type"


def test_http_invalid_configuration_fails_before_bind(monkeypatch):
    monkeypatch.setenv("CI_TRIAGE_PIPELINE", "missing")

    def bind(*args):
        pytest.fail("Server must not bind before valid initialization")

    monkeypatch.setattr(api.ThreadingHTTPServer, "server_bind", bind)
    with pytest.raises(ValueError, match="Unknown pipeline"):
        api.TriageServer(("127.0.0.1", 0))


def test_http_bind_failure_releases_backend(backend, monkeypatch):
    def bind(*args):
        raise OSError("test address unavailable")

    monkeypatch.setattr(api.ThreadingHTTPServer, "server_bind", bind)
    with pytest.raises(OSError, match="test address unavailable"):
        api.TriageServer(("127.0.0.1", 0), "positive-rules")
    assert len(backend.instances) == 1 and backend.instances[0].closed


def test_sample_viewer_receives_compression_before_diagnosis(backend, request_payload):
    from types import SimpleNamespace
    from unittest.mock import Mock

    request_payload["log"] = "setup\nerror TS2322: tipo inválido\n"
    body = json.dumps(request_payload).encode()
    connection = Mock()
    connection.makefile.return_value = io.BytesIO(
        b"POST /v1/triage HTTP/1.0\r\nAccept: application/x-ndjson\r\nContent-Type: application/json\r\n"
        + f"Content-Length: {len(body)}\r\n\r\n".encode()
        + body
    )
    pipeline = load_pipeline("identity-rules")
    server = SimpleNamespace(pipeline=pipeline, pipeline_lock=Lock())
    classify = pipeline.classifier.classify
    observed = []

    def capture(log):
        observed.append(connection.sendall.call_args.args[0])
        return classify(log)

    pipeline.classifier.classify = capture
    try:
        api.TriageHandler(connection, ("127.0.0.1", 0), server)
    finally:
        api.close_components(pipeline)
    headers, compressed, result = [call.args[0] for call in connection.sendall.call_args_list]
    assert b"application/x-ndjson" in headers
    assert observed == [compressed]
    assert json.loads(compressed) == {"compressedLog": "1 setup\n2 error TS2322: tipo inválido"}
    assert TriageResult.model_validate(json.loads(result)["result"]).cause == "type"
