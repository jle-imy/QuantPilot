"""Real log files and repeat configuration, without modifying the root logger."""

import logging

import pytest

from quantpilot.errors import LoggingError
from quantpilot.logging import configure_logging


@pytest.fixture(autouse=True)
def restore_logger():
    logger = logging.getLogger("quantpilot")
    old_handlers = logger.handlers[:]
    old_level, old_propagate = logger.level, logger.propagate
    logger.handlers = []
    yield
    for handler in logger.handlers[:]:
        logger.removeHandler(handler)
        handler.close()
    logger.handlers = old_handlers
    logger.setLevel(old_level)
    logger.propagate = old_propagate


def test_repeated_setup_writes_once_and_preserves_root(tmp_path, capsys):
    destination = tmp_path / "日志 [试验]" / "运行.log"
    root = logging.getLogger()
    original = (root.level, root.handlers[:])
    configure_logging("DEBUG", destination)
    logger = configure_logging("INFO", destination)
    logger.info("中文 unique-message")
    logger.debug("filtered-message")
    text = destination.read_text(encoding="utf-8")
    assert text.count("unique-message") == 1
    assert "中文" in text
    assert "filtered-message" not in text
    assert capsys.readouterr().err.count("unique-message") == 1
    assert (root.level, root.handlers) == original


def test_switching_log_destination_closes_old_handler(tmp_path):
    first, second = tmp_path / "first.log", tmp_path / "second.log"
    configure_logging(log_file=first).info("first-only")
    configure_logging(log_file=second).info("second-only")
    first.rename(tmp_path / "renamed.log")  # Windows denies this for an unclosed handle.
    assert "first-only" not in second.read_text(encoding="utf-8")
    assert "second-only" not in (tmp_path / "renamed.log").read_text(encoding="utf-8")


def test_foreign_handlers_are_preserved_and_file_can_be_disabled(tmp_path):
    logger = logging.getLogger("quantpilot")
    foreign = logging.NullHandler()
    logger.addHandler(foreign)
    path = tmp_path / "file.log"
    configure_logging(log_file=path)
    configure_logging().info("console-only")
    assert foreign in logger.handlers
    assert path.read_text(encoding="utf-8") == ""
    assert len(logger.handlers) == 2


def test_failed_setup_keeps_previous_logger_usable(tmp_path):
    existing = tmp_path / "existing.log"
    logger = configure_logging(log_file=existing)
    handlers = logger.handlers[:]
    blocker = tmp_path / "file-not-directory"
    blocker.write_text("keep", encoding="utf-8")
    with pytest.raises(LoggingError) as caught:
        configure_logging(log_file=blocker / "new.log")
    assert isinstance(caught.value.__cause__, OSError)
    assert logger.handlers == handlers
    logger.info("still-working")
    assert "still-working" in existing.read_text(encoding="utf-8")


def test_invalid_level_fails_before_creating_file(tmp_path):
    with pytest.raises(LoggingError):
        configure_logging("WRONG", tmp_path / "not-created.log")
    assert list(tmp_path.iterdir()) == []
