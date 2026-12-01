"""Configure only the quantpilot logger; preserve unrelated application handlers."""

from __future__ import annotations

import logging
from pathlib import Path

from quantpilot.config import LOG_LEVELS
from quantpilot.errors import LoggingError
from quantpilot.paths import validate_path

_HANDLER_PREFIX = "quantpilot.managed."


def configure_logging(level: str = "INFO", log_file: Path | None = None) -> logging.Logger:
    """Install stderr and optional UTF-8 file handlers, safely on repeated calls.

    Call at application startup, not concurrently from worker threads. Parent
    directories for an explicit log file are created only here. Handler names
    beginning with quantpilot.managed. are reserved for this module.
    """
    if not isinstance(level, str) or level not in LOG_LEVELS:
        raise LoggingError("Unsupported logging level")
    handlers: list[logging.Handler] = []
    try:
        if log_file is not None:
            validate_path(log_file)
        console = logging.StreamHandler()
        console.set_name(f"{_HANDLER_PREFIX}stderr")
        handlers.append(console)
        if log_file is not None:
            log_file.parent.mkdir(parents=True, exist_ok=True)
            file_handler = logging.FileHandler(log_file, encoding="utf-8")
            file_handler.set_name(f"{_HANDLER_PREFIX}file")
            handlers.append(file_handler)
    except (OSError, ValueError) as exc:
        for handler in handlers:
            handler.close()
        raise LoggingError(f"Cannot initialize log file: {log_file}") from exc
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    for handler in handlers:
        handler.setFormatter(formatter)
    logger = logging.getLogger("quantpilot")
    for previous in logger.handlers[:]:
        if (previous.get_name() or "").startswith(_HANDLER_PREFIX):
            logger.removeHandler(previous)
            previous.close()
    for handler in handlers:
        logger.addHandler(handler)
    logger.setLevel(level)
    logger.propagate = False
    return logger
