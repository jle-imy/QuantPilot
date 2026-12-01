"""Exercise daily timing, cancellation and shared-account failures without network or sleeps."""

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from threading import Event, current_thread, main_thread

import pytest
from test_tushare_daily import sample

from quantpilot.errors import DataValidationError
from quantpilot.screener import daily_schedule
from quantpilot.screener import tushare_daily as api
from quantpilot.screener.daily_schedule import DailySchedule, next_update
from quantpilot.screener.service import ScreenStatus


def test_slot_is_1800_beijing_even_on_a_non_china_host():
    before = datetime(2026, 11, 23, 9, 59, 59, tzinfo=UTC)
    slot = datetime(2026, 11, 23, 10, tzinfo=UTC)
    assert next_update(before) == slot
    assert next_update(slot) == slot + timedelta(days=1)


def test_scheduling_requires_manual_success_and_valid_pool():
    timer = DailySchedule()
    with pytest.raises(DataValidationError, match="手动"):
        timer.start("601398", Decimal(0), manual_success=False)
    for codes, threshold in (("", "1"), ("601398.SZ", "1"), ("601398", "NaN")):
        with pytest.raises(DataValidationError):
            timer.start(codes, Decimal(threshold), manual_success=True)
    assert timer.state is None


def test_real_worker_wakes_at_beijing_slot_with_a_synthetic_clock(monkeypatch):
    slot = datetime(2026, 11, 23, 10, tzinfo=UTC)

    class Clock(datetime):
        @classmethod
        def now(cls, tz):
            instant = slot - timedelta(seconds=1) if current_thread() is main_thread() else slot
            return instant.astimezone(tz)

    monkeypatch.setattr(daily_schedule, "datetime", Clock)
    monkeypatch.setenv("TUSHARE_TOKEN", "offline")
    monkeypatch.setattr(
        api,
        "_post",
        lambda body: sample(date.fromisoformat(json.loads(body)["params"]["end_date"])),
    )
    timer = DailySchedule()
    completed = Event()
    original = timer._run_due

    def run_due(now, cancel):
        original(now, cancel)
        completed.set()

    monkeypatch.setattr(timer, "_run_due", run_due)
    try:
        timer.start("601398.SH", Decimal(1000), manual_success=True)
        assert completed.wait(3)
        assert timer.state.last_run == slot
        assert timer.state.results[0].decision.status is ScreenStatus.SELECTED
        assert timer.state.next_run == slot + timedelta(days=1)
    finally:
        timer.stop()


def test_only_one_run_per_day_and_stop_invalidates_outstanding_work(monkeypatch):
    timer = DailySchedule()
    calls = []

    def post(body):
        query = json.loads(body)["params"]
        calls.append(query["ts_code"])
        last = date.fromisoformat(query["end_date"])
        return sample(last).replace(b"601398.SH", query["ts_code"].encode())

    monkeypatch.setattr(api, "_post", post)
    monkeypatch.setenv("TUSHARE_TOKEN", "offline")
    # Record the generation handed to a real worker. Advance its clock deterministically here.
    captured = []

    def worker(cancel):
        captured.append(cancel)
        ready.set()

    ready = Event()
    monkeypatch.setattr(timer, "_worker", worker)
    timer.start("601398,601398.SH，000001", Decimal(1000), manual_success=True)
    assert ready.wait(2)
    cancel = captured[0]
    slot = timer.state.next_run
    with pytest.raises(DataValidationError, match="已有"):
        timer.start("601398", Decimal(1000), manual_success=True)
    timer._run_due(slot - timedelta(seconds=1), cancel)
    assert not calls
    timer._run_due(slot, cancel)
    timer._run_due(slot + timedelta(minutes=1), cancel)
    assert calls == ["601398.SH", "000001.SZ"]
    assert all(r.decision.status is ScreenStatus.SELECTED for r in timer.state.results)
    assert timer.state.last_run == slot
    timer._run_due(slot + timedelta(days=2, hours=-3), cancel)
    assert timer.state.next_run == slot + timedelta(days=2) and len(calls) == 2
    monkeypatch.setattr(api, "_post", lambda body: b'{"code":2002,"msg":"invalid token"}')
    timer._run_due(timer.state.next_run, cancel)
    assert ["Token 无效" in r.error for r in timer.state.results] == [True, False]
    assert "未请求" in timer.state.results[1].error

    def cancel_on_response(body):
        timer.stop()
        return post(body)

    monkeypatch.setattr(api, "_post", cancel_on_response)
    timer._run_due(timer.state.next_run, cancel)
    assert timer.state is None and len(calls) == 3
