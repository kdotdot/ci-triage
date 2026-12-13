from importlib.resources import files

import pytest

from ci_triage.configuration import list_pipeline_configs, load_pipeline_config


def test_packaged_and_external_configs_without_models(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    expected = [
        "head-tail-rules",
        "identity-rules",
        "positive-rules",
        "qwen3-base-0-6",
        "qwen3-base-1-7",
        "qwen3-tuned-0-6",
        "qwen3-tuned-1-7",
    ]
    assert list_pipeline_configs() == expected
    for name in expected:
        assert load_pipeline_config(name).name == name
    content = files("ci_triage").joinpath("configs/pipelines/qwen3-base-1-7.toml").read_text()
    (tmp_path / "custom.toml").write_text(content)
    assert load_pipeline_config("./custom.toml") == load_pipeline_config(tmp_path / "custom.toml")
    # Path objects always denote files, even without suffix.
    (tmp_path / "custom").write_text(content)
    assert load_pipeline_config(tmp_path / "custom").name == "qwen3-base-1-7"


def test_missing_paths_do_not_fall_back(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(FileNotFoundError, match="positive-rules.toml"):
        load_pipeline_config("positive-rules.toml")
    with pytest.raises(FileNotFoundError):
        load_pipeline_config(tmp_path / "positive-rules")
    with pytest.raises(ValueError, match="available:"):
        load_pipeline_config("missing")


@pytest.mark.parametrize("content", ["broken = [", 'name = "incomplete"'])
def test_error_has_source_context(tmp_path, content):
    path = tmp_path / "bad.toml"
    path.write_text(content)
    with pytest.raises(ValueError, match="bad.toml"):
        load_pipeline_config(path)
