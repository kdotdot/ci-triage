import json
import sys
from types import SimpleNamespace

import pytest

from ci_triage import paths


@pytest.fixture
def backend(tmp_path, monkeypatch):
    """Local fake GGUFs and backend; no optional inference dependency or weights."""
    model_dir = tmp_path / "models"
    release = model_dir / "models-v1.0.0"
    release.mkdir(parents=True)
    for name in ("base", "tuned"):
        (release / f"{name}-Q4_K_M.gguf").write_bytes(b"fake gguf " + name.encode())
    monkeypatch.setattr(paths, "MODELS_DIR", model_dir)
    monkeypatch.setattr(paths, "ASSETS_CONFIG", paths.CONFIGS_DIR / "assets.toml")
    instances = []

    class Model:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            self.closed = False
            instances.append(self)

        def tokenize(self, text, *, add_bos, special):
            return list(text)

        def create_completion(self, **kwargs):
            assert len(kwargs["prompt"]) + kwargs["max_tokens"] <= self.kwargs["n_ctx"]
            return {
                "choices": [
                    {
                        "text": json.dumps(
                            {
                                "cause": "type",
                                "evidence_lines": [2],
                                "root_cause": "Type error",
                                "proposed_action": "escalate",
                            }
                        )
                    }
                ]
            }

        def close(self):
            assert not self.closed
            self.closed = True

    monkeypatch.setitem(
        sys.modules,
        "llama_cpp",
        SimpleNamespace(
            Llama=Model,
            LlamaGrammar=SimpleNamespace(from_json_schema=lambda *a, **k: object()),
        ),
    )
    return SimpleNamespace(instances=instances, model_dir=model_dir)


@pytest.fixture
def request_payload():
    return {
        "repo": "owner/repo",
        "ciProvider": "github-actions",
        "headSha": "sha",
        "jobName": "test",
        "log": "setup\nerror TS2322: bad type\n",
        "previousAttempts": [],
    }
