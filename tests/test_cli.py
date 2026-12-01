"""Exercise the installed package through real Python/console subprocesses."""

import json
import os
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path

import pytest

from quantpilot import __version__, get_version
from quantpilot.environment import EnvironmentReport, inspect_environment
from quantpilot.errors import (
    ConfigurationError,
    DataFetchError,
    DataValidationError,
    LoggingError,
    ProviderUnavailableError,
    QuantPilotError,
)


def run_cli(tmp_path, *args, console=False):
    env = os.environ.copy()
    env.pop("QUANTPILOT_CONFIG", None)
    env.pop("PYTHONPATH", None)
    executable = Path(sys.executable).with_name(
        "quantpilot.exe" if os.name == "nt" else "quantpilot"
    )
    command = [str(executable)] if console else [sys.executable, "-m", "quantpilot"]
    return subprocess.run(
        [*command, *args],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=20,
        check=False,
    )


def test_installed_version_matches_public_api():
    assert version("quantpilot") == __version__ == get_version()


@pytest.mark.parametrize("args", [("version",), ("--version",)])
@pytest.mark.parametrize("console", [False, True])
def test_version_entrypoints_work_outside_repo(tmp_path, args, console):
    result = run_cli(tmp_path, *args, console=console)
    assert result.returncode == 0, result.stderr
    assert __version__ in result.stdout
    assert result.stderr == ""


def test_doctor_reports_real_supported_environment(tmp_path):
    result = run_cli(tmp_path, "doctor", "--json")
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report["python_version"].startswith("3.11.")
    assert report["in_virtualenv"] and report["pip_available"] and report["ok"]
    assert Path(report["python_executable"]).samefile(sys.executable)
    assert inspect_environment().ok


@pytest.mark.parametrize("failed", ["python_supported", "in_virtualenv", "pip_available"])
def test_doctor_summary_requires_each_environment_condition(failed):
    values = {"python_supported": True, "in_virtualenv": True, "pip_available": True}
    values[failed] = False
    report = EnvironmentReport("3.11.0", "python", "Windows", package_version="0.1.0", **values)
    assert not report.ok
    assert report.as_dict()["ok"] is False


def test_config_command_is_read_only_and_check_initializes_logging(tmp_path):
    source = tmp_path / "配置 [本地].toml"
    source.write_text("[logging]\nto_file=true", encoding="utf-8")
    result = run_cli(tmp_path, "config", "--config", str(source))
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["cache_dir"] == str(tmp_path / "data" / "cache")
    assert not (tmp_path / "logs").exists()
    for _ in range(2):
        result = run_cli(tmp_path, "check", "--config", str(source))
        assert result.returncode == 0, result.stderr
        assert "M0 ready" in result.stdout
    assert (tmp_path / "logs" / "quantpilot.log").read_text(encoding="utf-8").count(
        "Configuration validated"
    ) == 2
    assert not (tmp_path / "data").exists()


@pytest.mark.parametrize("args", [(), ("unknown",), ("check", "--config", "missing.toml")])
def test_cli_usage_and_config_errors_have_nonzero_exit_without_traceback(tmp_path, args):
    result = run_cli(tmp_path, *args)
    assert result.returncode == 2
    assert result.stderr
    assert "Traceback" not in result.stderr


def test_cli_log_io_error_is_reported_without_traceback(tmp_path):
    (tmp_path / "logs").write_text("block directory", encoding="utf-8")
    source = tmp_path / "config.toml"
    source.write_text("[logging]\nto_file=true", encoding="utf-8")
    result = run_cli(tmp_path, "check", "--config", str(source))
    assert result.returncode == 2
    assert "Cannot initialize log file" in result.stderr
    assert "Traceback" not in result.stderr


def test_cli_pathological_toml_error_is_readable(tmp_path):
    source = tmp_path / "invalid.toml"
    source.write_text("logging=" + "[" * 600 + "]" * 600, encoding="utf-8")
    result = run_cli(tmp_path, "check", "--config", str(source))
    assert result.returncode == 2
    assert "Cannot load configuration" in result.stderr
    assert "Traceback" not in result.stderr


def test_exception_hierarchy_distinguishes_validation_from_fetch():
    for exception in (ConfigurationError, LoggingError, DataValidationError, DataFetchError):
        assert issubclass(exception, QuantPilotError)
    assert issubclass(DataValidationError, ValueError)
    assert issubclass(ProviderUnavailableError, DataFetchError)
    assert not issubclass(DataValidationError, DataFetchError)
