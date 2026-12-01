"""Exercise smoke orchestration with synthetic local providers; never request market data."""

import importlib.util
import json
import os
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import ModuleType

import pytest

from quantpilot.data import DailyBarsRequest, DailyBarsResult, OHLCVBar
from quantpilot.errors import DataFetchError


@pytest.fixture
def smoke(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    script = Path(__file__).resolve().parents[1] / "scripts" / "smoke_market.py"
    spec = importlib.util.spec_from_file_location("quantpilot_market_smoke_tests", script)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "_utc_now", lambda: "2026-11-11T00:00:00+00:00")
    monkeypatch.setattr(module, "_akshare_version", lambda: "1.20.37")
    return module


def _result(request: DailyBarsRequest) -> DailyBarsResult:
    # Invented prices deliberately marked in this test; not a recorded market response.
    bar = OHLCVBar(
        request.symbol,
        date(2024, 1, 2),
        Decimal("10.00"),
        Decimal("10.30"),
        Decimal("9.90"),
        Decimal("10.20"),
        1234,
        Decimal("12345.67"),
    )
    return DailyBarsResult(request, (bar,), "akshare-eastmoney", is_synthetic=False)


def test_import_is_offline_and_missing_authorization_exits_before_checks_or_provider(
    smoke: ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def forbidden(*args: object, **kwargs: object) -> None:
        pytest.fail("preflight/provider must not run without explicit authorization")

    monkeypatch.setattr(smoke, "AkshareDailyBarsProvider", forbidden)
    monkeypatch.setattr(smoke, "_offline_checks", forbidden)
    with pytest.raises(SystemExit) as exc:
        smoke.main([])
    assert exc.value.code == 2
    captured = capsys.readouterr()
    assert not captured.out
    assert "--allow-network" in captured.err


def test_success_runs_five_requests_with_fixed_limits_and_redacted_report(
    smoke: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    events: list[object] = []

    class FakeProvider:
        def __init__(self, *, timeout: float, max_attempts: int) -> None:
            assert (timeout, max_attempts) == (30.0, 1)

        def fetch_daily(self, request: DailyBarsRequest) -> DailyBarsResult:
            events.append(str(request.symbol))
            assert request.date_range.start == date(2024, 1, 2)
            assert request.date_range.end == date(2024, 1, 5)
            return _result(request)

    monkeypatch.setattr(smoke, "AkshareDailyBarsProvider", FakeProvider)
    monkeypatch.setattr(smoke.time, "sleep", lambda seconds: events.append(seconds))
    output = tmp_path / "summary.json"
    assert smoke.main(["--allow-network", "--output", str(output)]) == 0
    assert events == [
        "600000.SH",
        2.0,
        "000001.SZ",
        2.0,
        "300750.SZ",
        2.0,
        "688981.SH",
        2.0,
        "600000.SH",
    ]
    stdout = capsys.readouterr().out
    report = json.loads(stdout)
    assert report == json.loads(output.read_text(encoding="utf-8"))
    assert report["status"] == "passed"
    assert report["started_at_utc"] == report["finished_at_utc"]
    assert report["version"]["akshare"] == "1.20.37"
    assert report["checks"] == [
        {"name": "BJ_rejected", "status": "passed"},
        {"name": "QFQ_rejected", "status": "passed"},
    ]
    entries = report["requests"]
    assert len(entries) == 5 and all(entry["status"] == "passed" for entry in entries)
    assert all(entry["rowcount"] == 1 and entry["is_synthetic"] is False for entry in entries)
    assert all(entry["started_at_utc"] == report["started_at_utc"] for entry in entries)
    assert all(entry["finished_at_utc"] == report["finished_at_utc"] for entry in entries)
    assert entries[0]["normalized_sha256"] == entries[-1]["normalized_sha256"]
    assert len(entries[0]["normalized_sha256"]) == 64
    assert entries[0]["units"] == {"prices": "CNY/share", "volume": "shares", "amount": "CNY"}
    assert "10.00" not in stdout and "12345.67" not in stdout
    assert '"bars"' not in stdout and '"open"' not in stdout


def test_first_failure_stops_without_retry_and_remaining_requests_are_not_run(
    smoke: ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls: list[str] = []
    sleeps: list[float] = []

    class FakeProvider:
        def __init__(self, **kwargs: object) -> None:
            pass

        def fetch_daily(self, request: DailyBarsRequest) -> DailyBarsResult:
            calls.append(str(request.symbol))
            if len(calls) == 2:
                raise DataFetchError("private-token=secret upstream raw response")
            return _result(request)

    monkeypatch.setattr(smoke, "AkshareDailyBarsProvider", FakeProvider)
    monkeypatch.setattr(smoke.time, "sleep", sleeps.append)
    assert smoke.main(["--allow-network"]) == 1
    stdout = capsys.readouterr().out
    report = json.loads(stdout)
    assert calls == ["600000.SH", "000001.SZ"] and sleeps == [2.0]
    assert report["status"] == "failed"
    assert [entry["status"] for entry in report["requests"]] == [
        "passed",
        "failed",
        "not_run",
        "not_run",
        "not_run",
    ]
    assert report["requests"][1]["error"] == "data_fetch_failed"
    assert report["requests"][1]["safe_reason"] == "unclassified_failure"
    assert report["requests"][1]["started_at_utc"] is not None
    assert report["requests"][1]["finished_at_utc"] is not None
    assert all(entry["started_at_utc"] is None for entry in report["requests"][2:])
    assert all(entry["finished_at_utc"] is None for entry in report["requests"][2:])
    assert "private-token" not in stdout and "secret" not in stdout


@pytest.mark.parametrize("invalid_kind", ["empty", "synthetic", "wrong_source"])
def test_empty_synthetic_or_wrong_source_result_cannot_pass(
    invalid_kind: str,
    smoke: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    calls = []

    class FakeProvider:
        def __init__(self, **kwargs: object) -> None:
            pass

        def fetch_daily(self, request: DailyBarsRequest) -> DailyBarsResult:
            calls.append(request)
            result = _result(request)
            if invalid_kind == "empty":
                return replace(result, bars=())
            if invalid_kind == "synthetic":
                return replace(result, is_synthetic=True)
            return replace(result, provider="other-source")

    monkeypatch.setattr(smoke, "AkshareDailyBarsProvider", FakeProvider)
    monkeypatch.setattr(smoke.time, "sleep", lambda seconds: pytest.fail("must stop first"))
    assert smoke.main(["--allow-network"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert len(calls) == 1
    assert report["requests"][0]["error"] == "data_validation_failed"
    assert all(entry["status"] == "not_run" for entry in report["requests"][1:])


def test_repeated_first_security_change_fails_after_exactly_five_requests(
    smoke: ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls = []

    class FakeProvider:
        def __init__(self, **kwargs: object) -> None:
            pass

        def fetch_daily(self, request: DailyBarsRequest) -> DailyBarsResult:
            calls.append(request)
            result = _result(request)
            if len(calls) == 5:
                return replace(result, bars=(replace(result.bars[0], volume=1235),))
            return result

    monkeypatch.setattr(smoke, "AkshareDailyBarsProvider", FakeProvider)
    monkeypatch.setattr(smoke.time, "sleep", lambda seconds: None)
    assert smoke.main(["--allow-network"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert len(calls) == 5
    assert report["requests"][-1]["error"] == "repeat_result_changed"
    assert (
        report["requests"][0]["normalized_sha256"] != (report["requests"][-1]["normalized_sha256"])
    )


def test_failed_offline_preflight_never_constructs_provider(
    smoke: ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(smoke, "_offline_checks", lambda: [{"name": "BJ", "status": "failed"}])
    monkeypatch.setattr(
        smoke, "AkshareDailyBarsProvider", lambda **kwargs: pytest.fail("preflight failed")
    )
    assert smoke.main(["--allow-network"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["error"] == "offline_preflight_failed"
    assert all(entry["status"] == "not_run" for entry in report["requests"])


@pytest.mark.parametrize("path_kind", ["directory", "existing_file", "missing_parent", "reserved"])
def test_invalid_output_is_rejected_before_network_and_never_overwrites(
    path_kind: str,
    smoke: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    existing = tmp_path / "existing.json"
    if path_kind == "reserved" and os.name != "nt":
        pytest.skip("Windows reserved-name validation")
    existing.write_text("preserve", encoding="utf-8")
    output = {
        "directory": tmp_path,
        "existing_file": existing,
        "missing_parent": tmp_path / "absent" / "report.json",
        "reserved": tmp_path / "CON.json",
    }[path_kind]
    monkeypatch.setattr(smoke, "_run", lambda: pytest.fail("invalid output must precede network"))
    with pytest.raises(SystemExit) as exc:
        smoke.main(["--allow-network", "--output", str(output)])
    assert exc.value.code == 2
    assert existing.read_text(encoding="utf-8") == "preserve"
    assert not (tmp_path / "absent").exists()
    assert not capsys.readouterr().out


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("AKShare: upstream access restriction", "upstream_access_restriction"),
        ("upstream TLS or proxy failure", "tls_or_proxy_failure"),
        ("AKShare worker exceeded its total deadline", "total_deadline_exceeded"),
        ("upstream access restriction secret-token", "unclassified_failure"),
    ],
)
def test_safe_reasons_use_exact_allowlist_and_follow_bounded_cause_chain(
    smoke: ModuleType, message: str, expected: str
) -> None:
    root = DataFetchError(message)
    outer = DataFetchError("arbitrary private outer details")
    outer.__cause__ = root
    assert smoke._safe_reason(outer) == expected
    # Five exceptions (including the outer one) is the inspection limit.
    for _ in range(4):
        wrapper = DataFetchError("private wrapper")
        wrapper.__cause__ = outer
        outer = wrapper
    assert smoke._safe_reason(outer) == "unclassified_failure"


def test_cause_reason_is_more_specific_than_exhausted_attempts(smoke: ModuleType) -> None:
    outer = DataFetchError(
        "AKShare connection/timeout or temporary HTTP failure exhausted allowed attempts"
    )
    outer.__cause__ = DataFetchError("AKShare worker exceeded its total deadline")
    assert smoke._safe_reason(outer) == "total_deadline_exceeded"


def test_allowlisted_cause_reason_is_reported_without_raw_exception_text(
    smoke: ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    class FakeProvider:
        def __init__(self, **kwargs: object) -> None:
            pass

        def fetch_daily(self, request: DailyBarsRequest) -> DailyBarsResult:
            raise DataFetchError("private token=secret") from DataFetchError(
                "upstream access restriction"
            )

    monkeypatch.setattr(smoke, "AkshareDailyBarsProvider", FakeProvider)
    assert smoke.main(["--allow-network"]) == 1
    stdout = capsys.readouterr().out
    report = json.loads(stdout)
    assert report["requests"][0]["safe_reason"] == "upstream_access_restriction"
    assert "private" not in stdout and "secret" not in stdout


def test_report_write_failure_remains_safe_on_stdout(
    smoke: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    class FailingOutput:
        def __enter__(self) -> "FailingOutput":
            return self

        def __exit__(self, *args: object) -> None:
            raise OSError("private path and secret")

        def write(self, text: str) -> None:
            raise OSError("private path and secret")

    monkeypatch.setattr(smoke.Path, "open", lambda *args, **kwargs: FailingOutput())
    monkeypatch.setattr(smoke, "_run", lambda: {"status": "passed"})
    assert smoke.main(["--allow-network", "--output", str(tmp_path / "summary.json")]) == 1
    stdout = capsys.readouterr().out
    assert json.loads(stdout) == {"status": "failed", "error": "report_write_failed"}
    assert "private" not in stdout and "secret" not in stdout
