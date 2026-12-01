"""Installed CLI cache replay using only explicitly synthetic data."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ARGS = [
    "--symbol",
    "600000.SH",
    "--start",
    "2024-01-02",
    "--end",
    "2024-01-05",
    "--provider",
    "synthetic",
]


def cli(tmp_path, command, *options, console=False):
    executable = Path(sys.executable).with_name("quantpilot.exe")
    prefix = [str(executable)] if console else [sys.executable, "-I", "-m", "quantpilot"]
    environment = os.environ.copy()
    environment.pop("QUANTPILOT_CONFIG", None)
    return subprocess.run(
        [*prefix, command, *ARGS, "--cache-dir", str(tmp_path / "cache"), *options],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=20,
    )


def test_cli_miss_is_offline_and_does_not_create_directory(tmp_path):
    result = cli(tmp_path, "cache-status")
    assert result.returncode == 4, result.stderr
    assert json.loads(result.stdout)["state"] == "miss"
    result = cli(tmp_path, "cache-daily")
    assert result.returncode == 4 and "cache-only" in result.stderr
    assert not (tmp_path / "cache").exists()


def test_cli_publish_and_new_process_offline_replay_both_entrypoints(tmp_path):
    first = cli(tmp_path, "cache-daily", "--mode", "refresh", "--allow-provider")
    assert first.returncode == 0, first.stderr
    fresh = json.loads(first.stdout)
    assert fresh["cache"]["origin"] == "provider"
    assert fresh["data"]["is_synthetic"] is True and len(fresh["data"]["bars"]) == 3
    assert fresh["quality"]["unknowns"] and fresh["quality"]["warnings"]
    for console in (False, True):
        replay = cli(tmp_path, "cache-daily", console=console)
        assert replay.returncode == 0, replay.stderr
        cached = json.loads(replay.stdout)
        assert cached["cache"]["origin"] == "cache"
        assert cached["cache"]["revision"] == fresh["cache"]["revision"]
        assert cached["cache"]["observed_at"] == fresh["cache"]["observed_at"]
        assert cached["data"] == fresh["data"]
    status = cli(tmp_path, "cache-status")
    assert status.returncode == 0 and json.loads(status.stdout)["state"] == "hit"


def test_cli_stale_needs_explicit_policy_and_never_says_latest(tmp_path):
    assert cli(tmp_path, "cache-daily", "--mode", "refresh", "--allow-provider").returncode == 0
    assert cli(tmp_path, "cache-daily", "--max-age-seconds", "0").returncode == 4
    old = cli(tmp_path, "cache-daily", "--max-age-seconds", "0", "--allow-stale")
    assert old.returncode == 0
    report = json.loads(old.stdout)
    assert report["cache"]["state"] == "stale" and report["cache"]["origin"] == "cache"


def test_cli_corrupt_is_visible_and_is_never_replaced(tmp_path):
    assert cli(tmp_path, "cache-daily", "--mode", "refresh", "--allow-provider").returncode == 0
    target = next((tmp_path / "cache").glob("*.json"))
    target.write_bytes(b"invalid-cache")
    status = cli(tmp_path, "cache-status")
    assert status.returncode == 5
    assert json.loads(status.stdout)["state"] == "corrupt"
    refresh = cli(tmp_path, "cache-daily", "--mode", "refresh", "--allow-provider")
    assert refresh.returncode == 5 and "CacheCorruptError" in refresh.stderr
    assert "Traceback" not in refresh.stderr and target.read_bytes() == b"invalid-cache"


@pytest.mark.parametrize("value", ["nan", "inf", "-1", "1e100"])
def test_cli_bad_freshness_rejected_without_files(tmp_path, value):
    result = cli(tmp_path, "cache-daily", "--max-age-seconds", value)
    assert result.returncode == 2 and not (tmp_path / "cache").exists()


def test_cli_does_not_import_akshare_on_offline_miss(monkeypatch, capsys, tmp_path):
    from quantpilot import cli as entry
    from quantpilot.data.providers import akshare

    def forbidden(*args, **kwargs):
        pytest.fail("offline cache entry must not construct or call market provider")

    monkeypatch.setattr(akshare, "AkshareDailyBarsProvider", forbidden)
    args = [
        "cache-daily",
        "--symbol",
        "600000.SH",
        "--start",
        "2024-01-02",
        "--end",
        "2024-01-05",
        "--cache-dir",
        str(tmp_path / "absent"),
    ]
    assert entry.main(args) == 4
    assert not (tmp_path / "absent").exists() and not capsys.readouterr().out
