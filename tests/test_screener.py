"""Independent, offline acceptance coverage for the synthetic A-share screener."""

import json
import subprocess
import sys
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta, timezone
from decimal import Decimal, localcontext
from pathlib import Path
from typing import Any, cast

import pytest

from quantpilot.data import OHLCVBar, StockSymbol
from quantpilot.screener.inputs import SyntheticBarVersion, SyntheticPool
from quantpilot.screener.service import screen_pool
from quantpilot.screener.synthetic import make_demo_pool

_CHINA = timezone(timedelta(hours=8))
_TODAY = date(2026, 4, 30)
_SYMBOL = StockSymbol.parse("600001.SH")
_LIMIT = Decimal("1000")


def _at(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime.combine(day, time(hour, minute), _CHINA)


def _version(
    day: date,
    close: str,
    amount: int | None,
    *,
    available_at: datetime | None = None,
    previous: SyntheticBarVersion | None = None,
) -> SyntheticBarVersion:
    price = Decimal(close)
    bar = OHLCVBar(
        _SYMBOL, day, price, price, price, price, 1, Decimal(amount) if amount is not None else None
    )
    return SyntheticBarVersion.create(bar, available_at or _at(day, 15), previous=previous)


@pytest.fixture
def observed_pool() -> SyntheticPool:
    # Weekly observations make calendar padding distinguishable from the intended window.
    # Nineteen closes of 10 and one close of 12 give 202 / 20 = 10.1.
    # The sorted amounts have nine 500s, then 800 and 1200, then nine 1500s.
    amounts = [1500, 500] * 9 + [800, 1200]
    versions = [_version(_TODAY - timedelta(weeks=20), "90", 9000)]
    for index, amount in enumerate(amounts):
        day = _TODAY - timedelta(weeks=19 - index)
        versions.append(_version(day, "12" if day == _TODAY else "10", amount))
    return SyntheticPool((_SYMBOL,), tuple(versions))


def _report(
    pool: SyntheticPool,
    cutoff: datetime,
    *,
    screen_date: date = _TODAY,
    limit: Decimal = _LIMIT,
) -> dict[str, Any]:
    return screen_pool(pool, screen_date, cutoff, limit).to_dict()


def _decimal_value(value: object) -> Decimal:
    assert isinstance(value, str)
    return Decimal(value)


def test_demo_per_symbol_outcomes_match_the_hand_calculation() -> None:
    cutoff = _at(_TODAY, 16)
    report = _report(make_demo_pool(), cutoff)
    assert report["screen_date"] == _TODAY.isoformat()
    assert datetime.fromisoformat(report["cutoff"]) == cutoff
    assert report["is_synthetic"] is True
    assert isinstance(report["rule_version"], str) and report["rule_version"]
    assert _decimal_value(report["parameters"]["min_median_amount_cny"]) == _LIMIT
    assert report["counts"] == {"total": 6, "selected": 1, "not_selected": 2, "indeterminate": 3}

    rows = report["results"]
    assert [row["symbol"] for row in rows] == [f"{index:06d}.SZ" for index in range(1, 7)]
    assert [(row["status"], row["reasons"]) for row in rows] == [
        ("selected", ["conditions_met"]),
        ("not_selected", ["close_not_above_sma20"]),
        ("not_selected", ["median_amount_below_threshold"]),
        ("indeterminate", ["insufficient_history"]),
        ("indeterminate", ["no_bar_at_cutoff"]),
        ("indeterminate", ["missing_amount"]),
    ]
    assert [row["observation_count"] for row in rows] == [20, 20, 20, 19, 20, 20]
    assert [_decimal_value(row["median_amount_cny"]) for row in rows[:3]] == [
        Decimal("1000"),
        Decimal("1000"),
        Decimal("0"),
    ]
    selected, equal_price, _, short, late, missing = rows
    assert _decimal_value(selected["close"]) == Decimal("12")
    assert _decimal_value(selected["sma20"]) == Decimal("10.1")
    assert _decimal_value(equal_price["close"]) == _decimal_value(equal_price["sma20"]) == 10
    assert _decimal_value(short["close"]) == Decimal("12")
    assert short["sma20"] is short["median_amount_cny"] is None
    assert late["close"] is late["sma20"] is late["median_amount_cny"] is None
    assert all(item["trade_date"] < report["screen_date"] for item in late["input_versions"])
    assert _decimal_value(missing["sma20"]) == Decimal("10.1")
    assert missing["median_amount_cny"] is None


def test_window_uses_twenty_observed_dates_and_inclusive_amount_threshold(
    observed_pool: SyntheticPool,
) -> None:
    cutoff = _at(_TODAY, 15).astimezone(UTC)
    row = _report(observed_pool, cutoff)["results"][0]
    assert row["status"] == "selected"
    assert row["observation_count"] == 20
    assert _decimal_value(row["sma20"]) == Decimal("10.1")
    assert _decimal_value(row["median_amount_cny"]) == _LIMIT
    expected_versions = observed_pool.versions[1:]
    assert [item["trade_date"] for item in row["input_versions"]] == [
        version.bar.trade_date.isoformat() for version in expected_versions
    ]
    for item, version in zip(row["input_versions"], expected_versions, strict=True):
        assert item["revision"] == 1
        assert item["snapshot_id"] == version.snapshot.snapshot_id
        assert _decimal_value(item["close"]) == version.bar.close
        assert _decimal_value(item["amount_cny"]) == version.bar.amount
        assert datetime.fromisoformat(item["available_at"]) == _at(version.bar.trade_date, 15)

    row = _report(observed_pool, cutoff, limit=Decimal("1000.0001"))["results"][0]
    assert row["reasons"] == ["median_amount_below_threshold"]


def test_zero_amounts_can_meet_a_zero_threshold() -> None:
    rows = _report(make_demo_pool(), _at(_TODAY, 16), limit=Decimal("0"))["results"]
    assert rows[2]["status"] == "selected"
    assert _decimal_value(rows[2]["median_amount_cny"]) == Decimal("0")
    assert rows[5]["reasons"] == ["missing_amount"]


def test_fractional_median_and_ma_ignore_callers_decimal_precision(
    observed_pool: SyntheticPool,
) -> None:
    versions = observed_pool.versions
    revised_amounts = (
        _version(versions[-2].bar.trade_date, "10", 951),
        _version(_TODAY, "12", 1050),
    )
    pool = replace(observed_pool, versions=(*versions[:-2], *revised_amounts))
    with localcontext(prec=2) as context:
        row = _report(pool, _at(_TODAY, 16), limit=Decimal("1000.5"))["results"][0]
        assert context.prec == 2
        assert _decimal_value(row["median_amount_cny"]) == Decimal("1000.5")
        assert _decimal_value(row["sma20"]) == Decimal("10.1")
        assert row["status"] == "selected"
        context.capitals = 0
        report = _report(pool, _at(_TODAY, 16), limit=Decimal("1E+3"))
        assert report["parameters"]["min_median_amount_cny"] == "1E+3"


def test_member_order_does_not_change_the_report() -> None:
    pool = make_demo_pool()
    reverse_members = replace(pool, symbols=tuple(reversed(pool.symbols)))
    assert _report(reverse_members, _at(_TODAY, 16)) == _report(pool, _at(_TODAY, 16))


def test_missing_amount_precedes_rule_failures_and_older_complete_data(
    observed_pool: SyntheticPool,
) -> None:
    old = observed_pool.versions
    missing = _version(old[10].bar.trade_date, "10", None)
    equal_close = _version(_TODAY, "10", 1200)
    pool = replace(observed_pool, versions=(*old[:10], missing, *old[11:-1], equal_close))
    row = _report(pool, _at(_TODAY, 15), limit=Decimal("9999"))["results"][0]
    assert row["status"] == "indeterminate"
    assert row["reasons"] == ["missing_amount"]
    assert _decimal_value(row["close"]) == _decimal_value(row["sma20"]) == 10
    assert row["median_amount_cny"] is None
    input_ids = {item["snapshot_id"] for item in row["input_versions"]}
    assert missing.snapshot.snapshot_id in input_ids
    assert old[0].snapshot.snapshot_id not in input_ids


def test_appending_late_today_never_changes_earlier_report(observed_pool: SyntheticPool) -> None:
    before = _at(_TODAY, 16)
    on_time_history = replace(observed_pool, versions=observed_pool.versions[:-1])
    late = _version(_TODAY, "12", 1200, available_at=_at(_TODAY, 17))
    with_late = replace(observed_pool, versions=(*on_time_history.versions, late))
    earlier = _report(on_time_history, before)
    assert _report(with_late, before) == earlier
    assert earlier["results"][0]["reasons"] == ["no_bar_at_cutoff"]

    row = _report(with_late, _at(_TODAY, 17))["results"][0]
    assert row["status"] == "selected"
    assert row["input_versions"][-1]["snapshot_id"] == late.snapshot.snapshot_id


def test_later_revision_and_future_trade_date_are_isolated(
    observed_pool: SyntheticPool,
) -> None:
    before = _at(_TODAY, 16)
    next_day = _TODAY + timedelta(days=7)
    original = observed_pool.versions[-1]
    revision = _version(_TODAY, "8", 1200, available_at=_at(next_day, 15), previous=original)
    future = _version(next_day, "100", 50_000, available_at=_at(next_day, 15, 1))
    revised_pool = replace(observed_pool, versions=(*observed_pool.versions, revision))
    extended_pool = replace(revised_pool, versions=(*revised_pool.versions, future))

    assert _report(extended_pool, before) == _report(observed_pool, before)
    latest = _report(extended_pool, _at(next_day, 16), limit=Decimal("1001"))
    assert latest == _report(revised_pool, _at(next_day, 16), limit=Decimal("1001"))
    row = latest["results"][0]
    assert row["status"] == "not_selected"
    assert row["reasons"] == ["close_not_above_sma20", "median_amount_below_threshold"]
    assert row["observation_count"] == 20
    assert _decimal_value(row["close"]) == Decimal("8")
    assert _decimal_value(row["sma20"]) == Decimal("9.9")
    assert _decimal_value(row["median_amount_cny"]) == _LIMIT
    assert row["input_versions"][-1]["snapshot_id"] == revision.snapshot.snapshot_id
    assert row["input_versions"][-1]["revision"] == 2

    future_row = _report(extended_pool, _at(next_day, 16), screen_date=next_day)["results"][0]
    assert _decimal_value(future_row["close"]) == Decimal("100")
    assert future_row["input_versions"][-1]["snapshot_id"] == future.snapshot.snapshot_id


def test_member_with_no_history_is_included() -> None:
    report = _report(SyntheticPool((_SYMBOL,), ()), _at(_TODAY, 15))
    assert report["counts"] == {"total": 1, "selected": 0, "not_selected": 0, "indeterminate": 1}
    assert report["results"] == [
        {
            "symbol": str(_SYMBOL),
            "status": "indeterminate",
            "reasons": ["no_bar_at_cutoff"],
            "observation_count": 0,
            "close": None,
            "sma20": None,
            "median_amount_cny": None,
            "input_versions": [],
        }
    ]


@pytest.mark.parametrize(
    ("screen_date", "cutoff", "limit"),
    [
        (datetime(2026, 4, 30), _at(_TODAY, 15), _LIMIT),
        (_TODAY, datetime(2026, 4, 30, 15), _LIMIT),
        (_TODAY, datetime(2026, 4, 30, 6, 59, 59, tzinfo=UTC), _LIMIT),
        (_TODAY, _at(_TODAY, 15), Decimal("-1")),
        (_TODAY, _at(_TODAY, 15), Decimal("NaN")),
        (_TODAY, _at(_TODAY, 15), Decimal("Infinity")),
        (_TODAY, _at(_TODAY, 15), 1000),
    ],
)
def test_service_rejects_invalid_parameters(
    screen_date: date, cutoff: datetime, limit: object
) -> None:
    with pytest.raises(ValueError):
        screen_pool(make_demo_pool(), screen_date, cutoff, cast(Decimal, limit))


def _cli(tmp_path: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-B", "-m", "quantpilot.screener.cli", *args],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )


def test_module_cli_matches_service_with_default_and_explicit_inputs(tmp_path: Path) -> None:
    default = _cli(tmp_path)
    assert default.returncode == 0, default.stderr
    assert default.stderr == ""
    assert json.loads(default.stdout) == _report(make_demo_pool(), _at(_TODAY, 16))

    cutoff = _at(_TODAY, 17).astimezone(UTC)
    explicit = _cli(
        tmp_path,
        "--date",
        _TODAY.isoformat(),
        "--cutoff",
        cutoff.isoformat(),
        "--min-median-amount-cny",
        "0",
    )
    assert explicit.returncode == 0, explicit.stderr
    assert explicit.stderr == ""
    assert json.loads(explicit.stdout) == _report(make_demo_pool(), cutoff, limit=Decimal("0"))
    assert list(tmp_path.iterdir()) == []


def test_module_cli_uses_no_external_operations_or_optional_dependencies(tmp_path: Path) -> None:
    program = """
import os, runpy, sys

def guard(event, args):
    if event.startswith(("socket.", "subprocess.", "os.system")):
        raise AssertionError("unexpected external operation: " + event)
    if event == "open":
        mode, flags = args[1:3]
        write_mode = isinstance(mode, str) and any(char in mode for char in "wax+")
        write_flags = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
        if write_mode or (isinstance(flags, int) and flags & write_flags):
            raise AssertionError("unexpected file write")
    if event in {"os.mkdir", "os.rename", "os.remove", "os.rmdir"}:
        raise AssertionError("unexpected filesystem mutation: " + event)

sys.addaudithook(guard)
try:
    runpy.run_module("quantpilot.screener.cli", run_name="__main__", alter_sys=True)
except SystemExit as exc:
    assert exc.code == 0, exc.code
assert {"akshare", "pandas", "numpy", "lightgbm", "streamlit"}.isdisjoint(sys.modules)
"""
    process = subprocess.run(
        [sys.executable, "-B", "-c", program],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )
    assert process.returncode == 0, process.stderr
    assert json.loads(process.stdout)["is_synthetic"] is True


@pytest.mark.parametrize(
    "args",
    [
        ("--date", "2026-02-30"),
        ("--cutoff", "2026-04-30T16:00:00"),
        ("--cutoff", "2026-04-30T06:59:59+00:00"),
        ("--cutoff", "2026-04-30T16:00:00+25:00"),
        ("--min-median-amount-cny", "bad"),
        ("--min-median-amount-cny", "-1"),
        ("--min-median-amount-cny", "NaN"),
    ],
)
def test_module_cli_rejects_invalid_inputs(tmp_path: Path, args: tuple[str, ...]) -> None:
    process = _cli(tmp_path, *args)
    assert process.returncode == 2, process.stderr
    assert process.stdout == ""
    assert process.stderr.strip()
    assert "Traceback" not in process.stderr
