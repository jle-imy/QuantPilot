"""Read-only runtime diagnostics (no installation or network activity)."""

from __future__ import annotations

import importlib.util
import platform
import sys
from dataclasses import asdict, dataclass

from quantpilot import __version__


@dataclass(frozen=True)
class EnvironmentReport:
    python_version: str
    python_executable: str
    platform: str
    in_virtualenv: bool
    python_supported: bool
    pip_available: bool
    package_version: str

    @property
    def ok(self) -> bool:
        """M0 requires Python 3.11 and an independent environment with pip."""
        return self.python_supported and self.in_virtualenv and self.pip_available

    def as_dict(self) -> dict[str, str | bool]:
        result: dict[str, str | bool] = asdict(self)
        result["ok"] = self.ok
        return result


def inspect_environment() -> EnvironmentReport:
    return EnvironmentReport(
        python_version=platform.python_version(),
        python_executable=sys.executable,
        platform=platform.platform(),
        in_virtualenv=sys.prefix != sys.base_prefix,
        python_supported=sys.version_info[:2] == (3, 11),
        pip_available=importlib.util.find_spec("pip") is not None,
        package_version=__version__,
    )
