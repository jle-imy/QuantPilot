"""Small, strict TOML configuration with explicit path resolution and no writes."""

from __future__ import annotations

import os
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from quantpilot.errors import ConfigurationError
from quantpilot.paths import validate_path

LOG_LEVELS = frozenset({"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"})


@dataclass(frozen=True)
class AppConfig:
    """Validated configuration; loading does not create directories."""

    cache_dir: Path
    log_dir: Path
    log_level: str = "INFO"
    log_to_file: bool = False

    def __post_init__(self) -> None:
        for name, value in (("cache_dir", self.cache_dir), ("log_dir", self.log_dir)):
            if not isinstance(value, Path) or not value.is_absolute():
                raise ConfigurationError(f"{name} must be an absolute pathlib.Path")
            try:
                validate_path(value)
            except ValueError as exc:
                raise ConfigurationError(f"Invalid {name}: {value}") from exc
        if not isinstance(self.log_level, str) or self.log_level not in LOG_LEVELS:
            raise ConfigurationError(
                "logging.level must be DEBUG, INFO, WARNING, ERROR or CRITICAL"
            )
        if type(self.log_to_file) is not bool:
            raise ConfigurationError("logging.to_file must be a boolean")

    def as_dict(self) -> dict[str, str | bool]:
        """Return JSON-compatible configuration for inspection."""
        return {
            "cache_dir": str(self.cache_dir),
            "log_dir": str(self.log_dir),
            "log_level": self.log_level,
            "log_to_file": self.log_to_file,
        }


def _resolve_path(value: str | Path, base: Path | None = None) -> Path:
    try:
        raw = str(value)
        if not raw.strip() or "\x00" in raw:
            raise ValueError("path must be nonempty and cannot contain NUL")
        path = Path(value).expanduser()
        validate_path(path)
        if path.is_absolute():
            return path.resolve()
        anchor = _resolve_path(base) if base is not None else Path.cwd()
        return (anchor / path).resolve()
    except (OSError, RuntimeError, ValueError) as exc:
        raise ConfigurationError(f"Invalid path: {value!s}") from exc


def _table(document: Mapping[str, object], name: str, allowed: set[str]) -> dict[str, object]:
    value = document.get(name, {})
    if not isinstance(value, dict):
        raise ConfigurationError(f"{name} must be a TOML table")
    result: dict[str, object] = {}
    for key, item in value.items():
        if not isinstance(key, str) or key not in allowed:
            raise ConfigurationError(f"Unknown {name} key: {key}")
        result[key] = item
    return result


def load_config(
    path: str | Path | None = None,
    *,
    base_dir: Path | None = None,
    environ: Mapping[str, str] | None = None,
) -> AppConfig:
    """Load explicit path, then QUANTPILOT_CONFIG, otherwise defaults.

    Relative config filenames resolve from base_dir (default: cwd). Paths inside
    a file resolve from that file's parent. No implicit file search takes place.
    Empty documents and omitted known keys use defaults; unknown keys are errors.
    """
    env = os.environ if environ is None else environ
    selected = path if path is not None else env.get("QUANTPILOT_CONFIG")
    document: dict[str, object] = {}
    if selected is not None:
        filename = _resolve_path(selected, base_dir)
        try:
            if not filename.is_file():
                raise OSError("Configuration path must be a regular file")
            # Accept UTF-8 BOM emitted by older Windows editors/PowerShell.
            document = tomllib.loads(filename.read_bytes().decode("utf-8-sig"))
        except (OSError, ValueError, RecursionError) as exc:
            raise ConfigurationError(f"Cannot load configuration: {filename}") from exc
        base = filename.parent
    else:
        base = _resolve_path(base_dir if base_dir is not None else Path("."))
    unknown = document.keys() - {"paths", "logging"}
    if unknown:
        raise ConfigurationError(f"Unknown configuration section: {', '.join(sorted(unknown))}")
    paths = _table(document, "paths", {"cache_dir", "log_dir"})
    logging = _table(document, "logging", {"level", "to_file"})
    resolved: dict[str, Path] = {}
    for key, default in (("cache_dir", "data/cache"), ("log_dir", "logs")):
        raw = paths.get(key, default)
        if not isinstance(raw, str):
            raise ConfigurationError(f"paths.{key} must be a string")
        resolved[key] = _resolve_path(raw, base)
    level = logging.get("level", "INFO")
    to_file = logging.get("to_file", False)
    if not isinstance(level, str):
        raise ConfigurationError("logging.level must be a string")
    if type(to_file) is not bool:
        raise ConfigurationError("logging.to_file must be a boolean")
    return AppConfig(resolved["cache_dir"], resolved["log_dir"], level, to_file)
