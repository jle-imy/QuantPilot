"""Configuration input boundaries and portable filesystem behavior."""

import os
from pathlib import Path

import pytest

from quantpilot.config import AppConfig, load_config
from quantpilot.errors import ConfigurationError


def test_defaults_are_absolute_and_do_not_write(tmp_path):
    config = load_config(base_dir=tmp_path, environ={})
    assert config.cache_dir == tmp_path / "data" / "cache"
    assert config.log_dir == tmp_path / "logs"
    assert config.log_level == "INFO"
    assert config.log_to_file is False
    assert list(tmp_path.iterdir()) == []


def test_empty_file_and_partial_config_use_defaults(tmp_path):
    source = tmp_path / "settings.toml"
    source.write_text("", encoding="utf-8")
    assert load_config(source) == load_config(base_dir=tmp_path, environ={})
    source.write_text('[logging]\nlevel = "DEBUG"', encoding="utf-8")
    config = load_config(source)
    assert config.log_level == "DEBUG"
    assert config.cache_dir == tmp_path / "data" / "cache"


def test_paths_resolve_from_config_parent_not_cwd(tmp_path, monkeypatch):
    directory = tmp_path / "研究 空格 [样本]"
    directory.mkdir()
    source = directory / "配置.toml"
    source.write_text(
        '[paths]\ncache_dir="缓存 [数据]"\nlog_dir="日志"\n'
        '[logging]\nlevel="WARNING"\nto_file=true\n',
        encoding="utf-8-sig",
    )
    monkeypatch.chdir(tmp_path)
    config = load_config(source)
    assert config.cache_dir == directory / "缓存 [数据]"
    assert config.log_dir == directory / "日志"
    assert config.log_to_file is True
    assert not config.cache_dir.exists()
    assert not config.log_dir.exists()


def test_explicit_file_precedes_environment_and_relative_filename_uses_base(tmp_path):
    source = tmp_path / "explicit.toml"
    source.write_text('[logging]\nlevel="ERROR"', encoding="utf-8")
    config = load_config(
        "explicit.toml", base_dir=tmp_path, environ={"QUANTPILOT_CONFIG": "missing.toml"}
    )
    assert config.log_level == "ERROR"
    assert load_config(base_dir=tmp_path, environ={"QUANTPILOT_CONFIG": str(source)}) == config


@pytest.mark.parametrize(
    "content",
    [
        "[broken",
        "[unknown]\nx=1",
        '[paths]\ncache_dri="typo"',
        "[logging]\ncolour=true",
        'paths="oops"',
        "logging=[]",
        "[paths]\ncache_dir=42",
        '[paths]\ncache_dir=""',
        '[paths]\nlog_dir="   "',
        '[paths]\nlog_dir="\\u0000"',
        '[logging]\nlevel="verbose"',
        "[logging]\nlevel=true",
        '[logging]\nto_file="false"',
        "[logging]\nto_file=1",
    ],
)
def test_invalid_configuration_is_rejected(tmp_path, content):
    source = tmp_path / "invalid.toml"
    source.write_text(content, encoding="utf-8")
    with pytest.raises(ConfigurationError):
        load_config(source)


def test_read_errors_keep_the_original_cause(tmp_path):
    for path in (tmp_path / "missing.toml", tmp_path):
        with pytest.raises(ConfigurationError) as caught:
            load_config(path)
        assert isinstance(caught.value.__cause__, OSError)
    source = tmp_path / "binary.toml"
    source.write_bytes(b"\xff\xfe\xfa")
    with pytest.raises(ConfigurationError) as caught:
        load_config(source)
    assert isinstance(caught.value.__cause__, UnicodeError)


@pytest.mark.parametrize("path", ["", "  ", "bad\x00path"])
def test_invalid_config_filename_is_not_silently_defaulted(tmp_path, path):
    with pytest.raises(ConfigurationError):
        load_config(path, base_dir=tmp_path)
    with pytest.raises(ConfigurationError):
        load_config(base_dir=tmp_path, environ={"QUANTPILOT_CONFIG": path})


def test_absolute_directory_and_parent_segments(tmp_path):
    source = tmp_path / "settings.toml"
    target = tmp_path / "绝对 缓存"
    source.write_text(f"[paths]\ncache_dir='{target}'\nlog_dir='sub/../logs'", encoding="utf-8")
    config = load_config(source)
    assert config.cache_dir == target
    assert config.log_dir == tmp_path / "logs"


@pytest.mark.skipif(os.name != "nt", reason="Windows-specific ambiguous paths")
@pytest.mark.parametrize("value", ["C:relative", "\\root-relative"])
def test_windows_drive_relative_paths_are_rejected(tmp_path, value):
    source = tmp_path / "settings.toml"
    source.write_text(f"[paths]\ncache_dir='{value}'", encoding="utf-8")
    with pytest.raises(ConfigurationError):
        load_config(source)


def test_direct_config_construction_is_validated(tmp_path):
    with pytest.raises(ConfigurationError):
        AppConfig(Path("relative"), tmp_path)
    with pytest.raises(ConfigurationError):
        AppConfig(tmp_path, tmp_path, log_level="INVALID")
    with pytest.raises(ConfigurationError):
        AppConfig(tmp_path, tmp_path, log_to_file=1)


@pytest.mark.skipif(os.name != "nt", reason="Windows DOS device")
def test_windows_device_is_not_treated_as_an_empty_config(tmp_path):
    with pytest.raises(ConfigurationError):
        load_config("NUL", base_dir=tmp_path)


def test_absolute_paths_do_not_depend_on_a_working_cwd(tmp_path, monkeypatch):
    def unavailable_cwd():
        raise FileNotFoundError("cwd was removed")

    source = tmp_path / "config.toml"
    source.write_text("", encoding="utf-8")
    monkeypatch.setattr(Path, "cwd", unavailable_cwd)
    assert load_config(base_dir=tmp_path, environ={}).cache_dir == tmp_path / "data" / "cache"
    assert load_config(source).log_dir == tmp_path / "logs"
    with pytest.raises(ConfigurationError):
        load_config(environ={})


@pytest.mark.parametrize(
    "content",
    [
        b'[logging]\rlevel="INFO"',
        b"[logging]\nto_file=" + b"9" * 4301,
        b"logging=" + b"[" * 600 + b"]" * 600,
    ],
)
def test_malformed_or_excessively_nested_toml_uses_configuration_error(tmp_path, content):
    source = tmp_path / "pathological.toml"
    source.write_bytes(content)
    with pytest.raises(ConfigurationError) as caught:
        load_config(source)
    assert caught.value.__cause__ is not None


@pytest.mark.skipif(os.name != "nt", reason="Windows filename restrictions")
@pytest.mark.parametrize("value", ["NUL", "sub/CON.txt", "bad?path", "file:stream", "ends."])
def test_invalid_windows_directory_names_are_rejected(tmp_path, value):
    source = tmp_path / "config.toml"
    source.write_text(f"[paths]\ncache_dir='{value}'", encoding="utf-8")
    with pytest.raises(ConfigurationError):
        load_config(source)
