import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

VARIABLES = ("ARTIFACTS_DIR", "DATASETS_DIR", "MODELS_DIR", "CONFIGS_DIR", "ASSETS_CONFIG", "XDG_DATA_HOME")
PACKAGE = Path(__file__).resolve().parents[2] / "src/ci_triage"


def paths(package_parent, cwd, overrides):
    env = {key: value for key, value in os.environ.items() if key not in VARIABLES}
    env.update(overrides)
    code = """import json, sys
sys.path.insert(0, sys.argv[1])
from ci_triage import paths
print(json.dumps({key: str(getattr(paths, key)) for key in
    ('ARTIFACTS_DIR', 'DATASETS_DIR', 'MODELS_DIR', 'CONFIGS_DIR', 'ASSETS_CONFIG')}))
"""
    result = subprocess.run(
        [sys.executable, "-B", "-c", code, str(package_parent)],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(result.stdout)


def test_paths_work_outside_checkout_and_installed_package(tmp_path):
    installed = tmp_path / "site-packages"
    shutil.copytree(PACKAGE, installed / "ci_triage", ignore=shutil.ignore_patterns("__pycache__"))
    env = {"XDG_DATA_HOME": str(tmp_path / "user-data")}
    source = paths(PACKAGE.parent, tmp_path, env)
    wheel = paths(installed, tmp_path, env)
    for key in ("ARTIFACTS_DIR", "DATASETS_DIR", "MODELS_DIR"):
        assert source[key] == wheel[key]
    assert wheel["MODELS_DIR"] == str(tmp_path / "user-data/ci-triage/models")
    assert Path(wheel["ASSETS_CONFIG"]).is_file()
    assert Path(wheel["ASSETS_CONFIG"]).is_relative_to(installed)


def test_explicit_paths_override_defaults(tmp_path):
    env = {name: str(tmp_path / name.lower()) for name in VARIABLES}
    result = paths(PACKAGE.parent, tmp_path, env)
    for key, value in result.items():
        assert value == env[key]


def test_home_default_is_independent_of_checkout(tmp_path):
    result = paths(PACKAGE.parent, tmp_path, {})
    assert result["ARTIFACTS_DIR"] == str(Path.home() / ".local/share/ci-triage")
