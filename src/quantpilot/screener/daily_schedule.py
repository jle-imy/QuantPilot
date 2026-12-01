"""One opt-in, memory-only watchlist timer for the running personal workbench."""

import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from threading import Event, Lock, Thread

from quantpilot.errors import DataValidationError, QuantPilotError
from quantpilot.screener import tushare_daily
from quantpilot.screener.service import WindowDecision
from quantpilot.screener.tushare_daily import BEIJING, daily_symbol


@dataclass(frozen=True, slots=True)
class TimedResult:
    code: str
    latest: date | None
    count: int
    decision: WindowDecision | None
    error: str = ""


@dataclass(frozen=True, slots=True)
class ScheduleState:
    codes: tuple[str, ...]
    threshold: Decimal
    next_run: datetime
    last_run: datetime | None = None
    results: tuple[TimedResult, ...] = ()
    running: bool = False


def next_update(now: datetime) -> datetime:
    local = now.astimezone(BEIJING)
    target = datetime.combine(local.date(), time(18), BEIJING)
    return target if target > local else target + timedelta(days=1)


class DailySchedule:
    """The server owns this timer. Stop invalidates in-flight publications."""

    def __init__(self, *, available: Callable[[], bool] | None = None) -> None:
        self._lock = Lock()
        self._cancel = Event()
        self._state: ScheduleState | None = None
        self._available = available

    @property
    def state(self) -> ScheduleState | None:
        with self._lock:
            return self._state

    def start(self, watchlist: str, threshold: Decimal, *, manual_success: bool) -> None:
        if manual_success is not True:
            raise DataValidationError("请先在本页成功手动更新一只股票。")
        codes = tuple(
            dict.fromkeys(daily_symbol(v) for v in re.split(r"[,，\s]+", watchlist.strip()) if v)
        )
        if not 1 <= len(codes) <= 10:
            raise DataValidationError("请输入 1 至 10 只自选股，用逗号或空格分隔。")
        if not threshold.is_finite() or threshold < 0:
            raise DataValidationError("成交额门槛须为有限非负数。")
        with self._lock:
            if self._available is not None and not self._available():
                raise DataValidationError("当前模式已禁用定时更新。")
            if self._state is not None:
                raise DataValidationError("已有定时任务。更换自选池前请先停止。")
            cancel = Event()
            self._cancel = cancel
            self._state = ScheduleState(codes, threshold, next_update(datetime.now(BEIJING)))
            try:
                Thread(
                    target=self._worker, args=(cancel,), daemon=True, name="daily-watchlist"
                ).start()
            except RuntimeError as exc:
                self._state = None
                raise DataValidationError("无法启动本机定时任务。") from exc

    def stop(self) -> None:
        with self._lock:
            self._cancel.set()
            self._state = None

    def _can_run(self, cancel: Event) -> bool:
        """Check the current worker and retire its schedule if disabled, under the lock."""
        if cancel.is_set():
            return False
        if self._available is not None and not self._available():
            cancel.set()
            self._state = None
            return False
        return True

    def _worker(self, cancel: Event) -> None:
        while not cancel.is_set():
            self._run_due(datetime.now(BEIJING), cancel)
            state = self.state
            if state is None:
                return
            delay = (state.next_run - datetime.now(BEIJING)).total_seconds()
            cancel.wait(max(0, min(delay, 30)))

    def _run_due(self, now: datetime, cancel: Event) -> None:
        with self._lock:
            if not self._can_run(cancel):
                return
            state = self._state
            if state is None or now < state.next_run or state.running:
                return
            next_run = next_update(now)
            if now.astimezone(BEIJING).hour < 18:
                # Resumed after sleeping through yesterday's slot. Do not replay missed dates.
                self._state = replace(state, next_run=next_run)
                return
            self._state = replace(state, next_run=next_run, running=True)
        results = []
        for code in state.codes:
            with self._lock:
                if not self._can_run(cancel):
                    return
            try:
                history = tushare_daily.refresh_daily(code, enabled=True)
                day, count, decision = history.screen(history.rows[-1].trade_date, state.threshold)
                results.append(TimedResult(code, day, count, decision))
            except QuantPilotError as exc:
                results.append(TimedResult(code, None, 0, None, str(exc)))
                if isinstance(exc, tushare_daily.AccountError):
                    for remaining in state.codes[len(results) :]:
                        results.append(
                            TimedResult(remaining, None, 0, None, "账号受限，本轮未请求")
                        )
                    break
        with self._lock:
            if self._can_run(cancel):
                self._state = replace(
                    state, last_run=now, next_run=next_run, results=tuple(results)
                )
