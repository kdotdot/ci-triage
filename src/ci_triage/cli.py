"""JSON request from a file or stdin; JSON result on stdout."""

import argparse
import sys
from pathlib import Path

from .configuration import list_pipeline_configs, load_pipeline
from .configuration.factory import close_components
from .contracts import TriageRequest
from .runtime import DEFAULT_PIPELINE, run_safely


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("request", nargs="?", default="-", help="TriageRequest JSON file, or - for stdin")
    parser.add_argument("--pipeline", default=DEFAULT_PIPELINE, help="Packaged name or explicit pipeline TOML path")
    parser.add_argument("--list-pipelines", action="store_true")
    args = parser.parse_args(argv)
    if args.list_pipelines:
        print("\n".join(list_pipeline_configs()))
        return 0
    try:
        raw = sys.stdin.read() if args.request == "-" else Path(args.request).read_bytes()
        request = TriageRequest.model_validate_json(raw)
        pipeline = load_pipeline(args.pipeline)
    except (ValueError, OSError, ImportError) as exc:
        print(f"ci-triage: {exc}", file=sys.stderr)
        return 2
    try:
        print("ci-triage: INIT OK")
        result = run_safely(pipeline, request)
        print(result.model_dump_json(by_alias=True))
        return 0
    finally:
        close_components(pipeline)


if __name__ == "__main__":
    raise SystemExit(main())
