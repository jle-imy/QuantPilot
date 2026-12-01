"""Installed offline CLI integration with synthetic data and read-only cache replay."""

import json
import os
import subprocess
import sys
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from quantpilot.data.cache.bindings import synthetic_identity
from quantpilot.data.cache.store import LocalDailyBarsCache
from quantpilot.data.contracts import DailyBarsRequest, DateRange, StockSymbol
from quantpilot.data.synthetic import SyntheticDailyBarsProvider

ARGS = ["--symbol", "600000.SH", "--start", "2024-01-02", "--end", "2024-01-05"]


def cli(tmp_path, *options, console=False):
    command = (
        [str(Path(sys.executable).with_name("quantpilot.exe"))]
        if console
        else [sys.executable, "-I", "-m", "quantpilot"]
    )
    environment = {
        key: value for key, value in os.environ.items() if not key.upper().startswith("PYTHON")
    }
    environment.pop("QUANTPILOT_CONFIG", None)
    return subprocess.run(
        [*command, "indicators", *ARGS, *options],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=20,
    )


@pytest.mark.parametrize("console", [False, True])
def test_both_installed_entries_emit_aligned_offline_json(tmp_path, console):
    response = cli(tmp_path, "--window", "2", "--span", "2", "--period", "2", console=console)
    assert response.returncode == 0, response.stderr
    report = json.loads(response.stdout)
    assert report["source"] == {"origin": "synthetic", "cache_state": None, "stale_reason": None}
    assert [row["request"]["name"] for row in report["results"]] == ["ma", "ema", "macd", "rsi"]
    assert report["results"][0]["series"][0]["values"] == [None, "10.30", "10.40"]
    for result in report["results"]:
        assert result["dates"] == ["2024-01-02", "2024-01-04", "2024-01-05"]
        assert result["input_metadata"]["is_synthetic"] is True
        assert result["input_metadata"]["revision"] is None
        assert result["input_metadata"]["observed_at"] is None
        assert all(len(series["values"]) == 3 for series in result["series"])
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "options",
    [
        ["--indicator", "ma", "--window", "0"],
        ["--indicator", "ema", "--span", "-1"],
        ["--indicator", "macd", "--fast", "26", "--slow", "12"],
        ["--indicator", "rsi", "--price-field", "open"],
        ["--indicator", "ma", "--span", "2"],
        ["--indicator", "rsi", "--seed", "sma"],
        ["--source", "cache"],
        ["--cache-dir", "ignored"],
        ["--max-age-seconds", "nan"],
        ["--allow-stale"],
        ["--allow-network"],
    ],
)
def test_invalid_or_ignored_options_fail_without_io(tmp_path, options):
    response = cli(tmp_path, *options)
    assert response.returncode == 2 and not response.stdout
    assert "Traceback" not in response.stderr and list(tmp_path.iterdir()) == []


def test_cache_miss_cannot_trigger_provider_or_create_files(tmp_path):
    response = cli(
        tmp_path,
        "--source",
        "cache",
        "--cache-provider",
        "akshare",
        "--cache-dir",
        str(tmp_path / "missing"),
    )
    assert response.returncode == 4 and "cache-only" in response.stderr
    assert not (tmp_path / "missing").exists()


def publish(tmp_path):
    request = DailyBarsRequest(
        StockSymbol.parse("600000.SH"), DateRange(date(2024, 1, 2), date(2024, 1, 5))
    )
    source = SyntheticDailyBarsProvider().fetch_daily(request)
    identity = synthetic_identity(request)
    root = tmp_path / "cache"
    record = LocalDailyBarsCache(root).write(
        identity, source, datetime.now(UTC), refresh_reason="synthetic-test", expected_revision=None
    )
    return root, identity, record


def test_cache_analysis_is_read_only_and_preserves_provenance_and_stale_state(tmp_path):
    root, _, record = publish(tmp_path)
    before = {path.name: (path.read_bytes(), path.stat().st_mtime_ns) for path in root.iterdir()}
    options = ["--source", "cache", "--cache-provider", "synthetic", "--cache-dir", str(root)]
    response = cli(tmp_path, *options, "--max-age-seconds", "0")
    assert response.returncode == 4
    allowed = cli(tmp_path, *options, "--max-age-seconds", "0", "--allow-stale")
    assert allowed.returncode == 0, allowed.stderr
    report = json.loads(allowed.stdout)
    assert report["source"] == {
        "origin": "cache",
        "cache_state": "stale",
        "stale_reason": "max_age_reached",
    }
    for result in report["results"]:
        metadata = result["input_metadata"]
        assert metadata["revision"] == record.revision
        assert metadata["source_content_hash"] == record.content_hash
        assert metadata["observed_at"] == record.observed_at.isoformat()
    assert before == {
        path.name: (path.read_bytes(), path.stat().st_mtime_ns) for path in root.iterdir()
    }


def test_corrupt_cache_is_reported_without_refresh_or_overwrite(tmp_path):
    root, identity, _ = publish(tmp_path)
    target = root / f"{identity.key}.json"
    target.write_bytes(b"bad-cache")
    response = cli(
        tmp_path, "--source", "cache", "--cache-provider", "synthetic", "--cache-dir", str(root)
    )
    assert response.returncode == 5 and "CacheCorruptError" in response.stderr
    assert target.read_bytes() == b"bad-cache" and not response.stdout


def test_calculation_failure_exit_code_is_stable(monkeypatch, capsys):
    from quantpilot import cli as entry
    from quantpilot import indicator_cli
    from quantpilot.errors import IndicatorCalculationError

    def unavailable(*args, **kwargs):
        raise IndicatorCalculationError("test arithmetic failure")

    monkeypatch.setattr(indicator_cli, "calculate_many", unavailable)
    assert entry.main(["indicators", *ARGS]) == 7
    captured = capsys.readouterr()
    assert not captured.out and "IndicatorCalculationError" in captured.err


def test_core_import_and_calculation_have_no_storage_or_network_dependency(tmp_path):
    code = """
import sys
sys.dont_write_bytecode = True
def audit(event, args):
    if event.startswith("socket.") or event in ("os.mkdir", "os.remove", "os.rename"):
        raise AssertionError(event)
sys.addaudithook(audit)
from quantpilot.indicators.engine import calculate
from quantpilot.indicators.contracts import IndicatorRequest, IndicatorName, MAParameters
from quantpilot.data.synthetic import SyntheticDailyBarsProvider
from quantpilot.data.contracts import DailyBarsRequest, DateRange, StockSymbol
from datetime import date
query = DailyBarsRequest(
    StockSymbol.parse("600000.SH"), DateRange(date(2024,1,2),date(2024,1,5))
)
data = SyntheticDailyBarsProvider().fetch_daily(query)
output = calculate(data, IndicatorRequest(IndicatorName.MA, MAParameters(2)))
assert output.series[0].warmup_count == 1
blocked = ("quantpilot.data.cache", "quantpilot.data.providers", "quantpilot.cli")
assert not any(name.startswith(blocked) for name in sys.modules)
assert not {"akshare", "pandas", "numpy", "requests"}.intersection(sys.modules)
"""
    result = subprocess.run(
        [sys.executable, "-I", "-c", code], cwd=tmp_path, capture_output=True, text=True, timeout=20
    )
    assert result.returncode == 0, result.stderr
    assert list(tmp_path.iterdir()) == []
