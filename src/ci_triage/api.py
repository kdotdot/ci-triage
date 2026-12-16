"""Local HTTP adapter with one pipeline per server and serialized backend access."""

import argparse
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock

from pydantic import ValidationError

from .configuration import load_pipeline
from .configuration.factory import close_components
from .contracts import TriageRequest
from .pipeline import PipelineTrace
from .runtime import DEFAULT_PIPELINE, run_safely


class TriageServer(ThreadingHTTPServer):
    # Join request threads before closing the shared model on server shutdown.
    daemon_threads = False

    def __init__(self, address, pipeline_name=None):
        self.pipeline = load_pipeline(pipeline_name or os.getenv("CI_TRIAGE_PIPELINE") or DEFAULT_PIPELINE)
        self.pipeline_lock = Lock()
        ready = False
        try:
            super().__init__(address, TriageHandler)
            ready = True
        finally:
            if not ready:
                close_components(self.pipeline)

    def server_close(self):
        super().server_close()
        if self.pipeline is not None:
            close_components(self.pipeline)
            self.pipeline = None


class TriageHandler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(10)  # Bound idle reads; this is not an inference deadline.

    def respond(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def write_event(self, payload):
        self.wfile.write((json.dumps(payload, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8"))
        self.wfile.flush()

    def do_POST(self):
        if self.path != "/v1/triage":
            self.respond(404, {"error": "Not found"})
            return
        if self.headers.get_content_type() != "application/json":
            self.respond(415, {"error": "Expected application/json"})
            return
        lengths = self.headers.get_all("Content-Length", [])
        if self.headers.get("Transfer-Encoding") or len(lengths) != 1:
            self.respond(400, {"error": "One Content-Length header is required; chunked requests are unsupported"})
            return
        try:
            length = int(lengths[0])
            if length <= 0:
                raise ValueError("Invalid Content-Length")
            raw = self.rfile.read(length)
            if len(raw) != length:
                raise ValueError("Incomplete request body")
            request = TriageRequest.model_validate_json(raw)
        except (ValidationError, ValueError):
            self.respond(400, {"error": "Invalid TriageRequest JSON"})
            return
        except TimeoutError:
            self.respond(408, {"error": "Request body read timed out"})
            return
        # The sample viewer can display compression while inference is still running.
        trace = None
        if self.headers.get("Accept") == "application/x-ndjson":
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
            self.send_header("Connection", "close")
            self.end_headers()
            trace = PipelineTrace(on_compressed=lambda log: self.write_event({"compressedLog": log.render()}))

        # Covers tokenization, compression and inference, including use of the
        # diagnoser's vocabulary outside its existing inference-only lock.
        with self.server.pipeline_lock:
            result = run_safely(self.server.pipeline, request, trace=trace)
        payload = result.model_dump(mode="json", by_alias=True)
        if trace is None:
            self.respond(200, payload)
        else:
            try:
                self.write_event({"result": payload})
            except (ConnectionError, TimeoutError):
                return  # The client may have timed out during inference.


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pipeline", "--config", dest="pipeline", help="Override CI_TRIAGE_PIPELINE")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args(argv)
    try:
        server = TriageServer((args.host, args.port), args.pipeline)
    except (ValueError, OSError, ImportError) as exc:
        print(f"ci-triage-server: {exc}", file=sys.stderr)
        return 2
    try:
        with server:
            print(f"ci-triage listening on http://{args.host}:{server.server_port}", file=sys.stderr)
            server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
