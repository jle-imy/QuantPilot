"""Deterministic fictional weekday observations for multi-stock research."""

from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal, localcontext
from typing import NamedTuple

from quantpilot.backtest.ashare import CorporateAction, ex_reference_price, price_limits
from quantpilot.data.contracts import OHLCVBar, StockSymbol
from quantpilot.indicators.precision import indicator_context
from quantpilot.screener.service import DailyHistory, ScreenDay


@dataclass(frozen=True, slots=True)
class SyntheticMember:
    history: DailyHistory
    style: str
    corporate_actions: tuple[CorporateAction, ...]
    is_synthetic: bool = field(default=True, init=False)


class BenchmarkPoint(NamedTuple):
    day: date
    close: Decimal


@dataclass(frozen=True, slots=True)
class SyntheticBenchmark:
    points: tuple[BenchmarkPoint, ...]
    is_synthetic: bool = field(default=True, init=False)


@dataclass(frozen=True, slots=True)
class SyntheticUniverse:
    members: tuple[SyntheticMember, ...]
    benchmark: SyntheticBenchmark
    is_synthetic: bool = field(default=True, init=False)


def _dates() -> tuple[date, ...]:
    day = date(2024, 1, 2)
    days: list[date] = []
    while len(days) < 200:
        if day.weekday() < 5:
            days.append(day)
        day += timedelta(days=1)
    return tuple(days)


def _member(symbol: StockSymbol, index: int, days: tuple[date, ...]) -> SyntheticMember:
    cent = Decimal(".01")
    style = ("趋势上行", "区间震荡", "持续阴跌", "停牌缺口", "强势领涨")[index % 5]
    previous = Decimal(16 + index)
    factor = Decimal(1)
    actions = []
    rows = []
    event_index = {4: 80, 16: 120}.get(index)
    if event_index is not None:
        style += " · 除权"
    if index == 10:
        style += " · 一字涨跌停"
    for i, day in enumerate(days):
        if index % 5 == 3 and 55 <= i < 62:
            continue
        opening = previous
        if i == event_index:
            action = CorporateAction(day, Decimal(2), Decimal(".20") if index == 4 else Decimal(0))
            reference = ex_reference_price(previous, action)
            opening = reference.quantize(cent)
            factor *= previous / reference
            actions.append(action)
        step = (
            3 + index // 5,
            4 if (i + index) % 24 < 12 else -4,
            -2,
            2 if i % 7 else -3,
            6 + index // 5,
        )[index % 5]
        close = opening + cent * step
        high, low = max(opening, close) + cent * 3, min(opening, close) - cent * 2
        if index == 10 and i in (45, 90):
            down, up = price_limits(symbol, previous)
            opening = high = low = close = up if i == 45 else down
        volume = 100 * (1100 + 11 * index + (i * 17) % 541)
        amount = ((opening + close) * volume / 2).quantize(cent)
        bar = OHLCVBar(symbol, day, opening, high, low, close, volume, amount)
        rows.append(ScreenDay(day, close, amount, bar, factor))
        previous = close
    return SyntheticMember(DailyHistory(str(symbol), tuple(rows)), style, tuple(actions))


def synthetic_universe() -> SyntheticUniverse:
    """Return 20 marked synthetic stocks and a separate synthetic broad-market index.

    The index uses all 200 weekdays. Suspended stocks omit dates from their own histories.
    No holiday calendar, provider or real constituent list is involved.
    """
    boards = ("600", "000", "300", "688")
    days = _dates()
    with localcontext(indicator_context()):
        members = tuple(
            _member(
                StockSymbol.parse(
                    f"{prefix}{800 + n:03}.{'SH' if prefix in ('600', '688') else 'SZ'}"
                ),
                board * 5 + n,
                days,
            )
            for board, prefix in enumerate(boards)
            for n in range(5)
        )
        benchmark = tuple(
            BenchmarkPoint(day, Decimal(1000) + Decimal(i) * Decimal(".42") + abs(i % 20 - 10) - 10)
            for i, day in enumerate(days)
        )
        return SyntheticUniverse(members, SyntheticBenchmark(benchmark))
