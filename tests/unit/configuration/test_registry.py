import subprocess
import sys

import pytest

from ci_triage.configuration.registry import REGISTRIES, compressor_identifier, resolve_component


def test_registry_resolves_all_and_is_immutable():
    for category, entries in REGISTRIES.items():
        for name in entries:
            assert callable(resolve_component(category, name))
        with pytest.raises(TypeError):
            entries["evil"] = "os:system"


@pytest.mark.parametrize(
    "category,name",
    [
        ("tokenizer", "rules"),
        ("policy", "llama-cpp"),
        ("compressor", "os:system"),
        ("diagnoser", "missing"),
    ],
)
def test_unknown_identifiers(category, name):
    with pytest.raises(ValueError, match="valid identifiers"):
        resolve_component(category, name)


def test_exporter_only_accepts_registered_compressors():
    assert compressor_identifier("head-tail") == "head-tail"
    assert compressor_identifier(REGISTRIES["compressor"]["positive-rules"]) == "positive-rules"
    with pytest.raises(ValueError, match="Unregistered"):
        compressor_identifier("os:system")


def test_import_and_validation_never_import_heavy_backends():
    code = """
import sys
from ci_triage.configuration import list_pipeline_configs, load_pipeline_config
for name in list_pipeline_configs():
    load_pipeline_config(name)
assert not {'torch', 'transformers', 'llama_cpp'} & sys.modules.keys()
"""
    subprocess.run([sys.executable, "-c", code], check=True)
