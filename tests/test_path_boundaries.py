"""Path validation through the public configuration and logging entry points."""

import logging
import os
from collections.abc import Iterator
from pathlib import Path
from typing import NoReturn

import pytest

from quantpilot.config import AppConfig, load_config
from quantpilot.errors import ConfigurationError, LoggingError
from quantpilot.logging import configure_logging

windows_only = pytest.mark.skipif(os.name != "nt", reason="Windows path syntax")


@pytest.fixture
def isolated_logger() -> Iterator[None]:
    logger = logging.getLogger("quantpilot")
    old_handlers = logger.handlers
    old_level, old_propagate = logger.level, logger.propagate
    logger.handlers = []
    try:
        yield
    finally:
        for handler in logger.handlers[:]:
            logger.removeHandler(handler)
            handler.close()
        logger.handlers = old_handlers
        logger.setLevel(old_level)
        logger.propagate = old_propagate


@windows_only
@pytest.mark.parametrize("root_relative", [True, False], ids=["root-relative", "drive-relative"])
def test_relative_config_rejects_ambiguous_windows_base(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, root_relative: bool
) -> None:
    source = tmp_path / "settings.toml"
    source.write_text("", encoding="utf-8")
    monkeypatch.chdir(tmp_path.parent)
    if root_relative:
        base = Path(tmp_path.root) / tmp_path.relative_to(tmp_path.anchor)
    else:
        base = Path(tmp_path.drive) / tmp_path.name

    with pytest.raises(ConfigurationError):
        load_config(source.name, base_dir=base, environ={})


@windows_only
def test_absolute_config_ignores_unused_ambiguous_windows_base(tmp_path: Path) -> None:
    source = tmp_path / "settings.toml"
    source.write_text("", encoding="utf-8")
    invalid_base = Path(tmp_path.drive) / "ambiguous"

    assert load_config(source, base_dir=invalid_base, environ={}).log_dir == tmp_path / "logs"


@windows_only
@pytest.mark.parametrize("field,component", [("cache_dir", "NUL"), ("log_dir", "logs.")])
def test_direct_config_rejects_invalid_absolute_windows_path(
    tmp_path: Path, field: str, component: str
) -> None:
    directories = {"cache_dir": tmp_path / "cache", "log_dir": tmp_path / "logs"}
    directories[field] = tmp_path / component

    with pytest.raises(ConfigurationError):
        AppConfig(**directories)


@windows_only
@pytest.mark.parametrize("component", ["NUL", "alias.log."])
def test_invalid_windows_log_file_fails_before_io(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, isolated_logger: None, component: str
) -> None:
    existing = tmp_path / "existing.log"
    logger = configure_logging(log_file=existing)
    handlers = logger.handlers[:]
    invalid_parent = tmp_path / "must-not-be-created"

    def unexpected_open(*args: object, **kwargs: object) -> NoReturn:
        pytest.fail("invalid log file reached FileHandler")

    monkeypatch.setattr(logging, "FileHandler", unexpected_open)
    with pytest.raises(LoggingError):
        configure_logging(log_file=invalid_parent / component)

    assert not invalid_parent.exists()
    assert logger.handlers == handlers
    logger.info("still working")
    assert "still working" in existing.read_text(encoding="utf-8")


def test_relative_unicode_log_file_remains_writable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, isolated_logger: None
) -> None:
    monkeypatch.chdir(tmp_path)
    destination = Path("本地 日志") / "运行.log"

    configure_logging(log_file=destination).info("中文 日志")

    assert "中文 日志" in (tmp_path / destination).read_text(encoding="utf-8")
