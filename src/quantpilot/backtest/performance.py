"""Decimal performance statistics from observed closing equity and realized exits."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, DecimalException, localcontext
from typing import Protocol

from quantpilot.backtest.contracts import ZERO, BacktestError, number
from quantpilot.indicators.precision import indicator_context

_SESSIONS_PER_YEAR = Decimal(252)


class EquityObservation(Protocol):
    @property
    def day(self) -> date: ...

    @property
    def equity(self) -> Decimal: ...


@dataclass(frozen=True, slots=True)
class MonthlyReturn:
    """Return through the last observed close of a calendar month."""

    year: int
    month: int
    return_rate: Decimal | None


@dataclass(frozen=True, slots=True)
class Performance:
    """Portfolio statistics, with None for quantities lacking a defined value."""

    annualized_return: Decimal | None
    annualized_volatility: Decimal | None
    sharpe_ratio: Decimal | None
    calmar_ratio: Decimal | None
    win_rate: Decimal | None
    profit_loss_ratio: Decimal | None
    monthly_returns: tuple[MonthlyReturn, ...]


def _monthly_returns(
    daily: tuple[EquityObservation, ...], initial_cash: Decimal
) -> tuple[MonthlyReturn, ...]:
    month_end_equities: dict[tuple[int, int], Decimal] = {}
    for row in daily:
        month_end_equities[row.day.year, row.day.month] = row.equity

    returns = []
    previous_equity = initial_cash
    for (year, month), equity in month_end_equities.items():
        rate = (equity - previous_equity) / previous_equity if previous_equity else None
        returns.append(MonthlyReturn(year, month, rate))
        previous_equity = equity
    return tuple(returns)


def _exit_statistics(
    realized_pnls: tuple[Decimal, ...],
) -> tuple[Decimal | None, Decimal | None]:
    if not realized_pnls:
        return None, None
    gains = [pnl for pnl in realized_pnls if pnl > ZERO]
    losses = [pnl for pnl in realized_pnls if pnl < ZERO]
    win_rate = Decimal(len(gains)) / len(realized_pnls)
    if not gains or not losses:
        return win_rate, None
    average_gain = sum(gains, ZERO) / len(gains)
    average_loss = -sum(losses, ZERO) / len(losses)
    return win_rate, average_gain / average_loss


def _daily_risk(
    daily: tuple[EquityObservation, ...], annual_risk_free_rate: Decimal
) -> tuple[Decimal | None, Decimal | None]:
    previous_rows = daily[:-1]
    if any(not row.equity for row in previous_rows):
        return None, None
    returns = [
        (current.equity - previous.equity) / previous.equity
        for previous, current in zip(previous_rows, daily[1:], strict=True)
    ]
    anchor = returns[0]
    offsets = [value - anchor for value in returns]
    count = len(offsets)
    mean_offset = sum(offsets, ZERO) / count
    variance = sum(((offset - mean_offset) ** 2 for offset in offsets), ZERO) / (count - 1)
    volatility = (variance * _SESSIONS_PER_YEAR).sqrt()
    if not volatility:
        return volatility, None
    excess = (anchor + mean_offset) * _SESSIONS_PER_YEAR - annual_risk_free_rate
    return volatility, excess / volatility


def calculate_performance(
    daily: tuple[EquityObservation, ...],
    initial_cash: Decimal,
    max_drawdown: Decimal,
    realized_pnls: tuple[Decimal, ...],
    annual_risk_free_rate: Decimal,
) -> Performance:
    """Use the first close as the daily anchor and 252 observed periods per year.

    Monthly returns start at initial cash and then use the previous observed month end.
    Each net realized sell counts once, including sales that break even.
    A return from zero equity is undefined. A complete loss can still produce a CAGR.
    """
    number(initial_cash, "initial_cash")
    if initial_cash == ZERO:
        raise BacktestError("initial_cash must be positive")
    number(max_drawdown, "max_drawdown", ZERO, Decimal(1))
    if not isinstance(annual_risk_free_rate, Decimal) or not annual_risk_free_rate.is_finite():
        raise BacktestError("annual_risk_free_rate must be a finite Decimal")
    if any(not isinstance(pnl, Decimal) or not pnl.is_finite() for pnl in realized_pnls):
        raise BacktestError("realized_pnls must contain only finite Decimal values")
    previous_day: date | None = None
    for row in daily:
        if type(row.day) is not date or (previous_day is not None and row.day <= previous_day):
            raise BacktestError("daily equity dates must be strictly increasing dates")
        if not isinstance(row.equity, Decimal) or not row.equity.is_finite() or row.equity < ZERO:
            raise BacktestError("closing equity must be a finite nonnegative Decimal")
        previous_day = row.day

    try:
        with localcontext(indicator_context()):
            monthly_returns = _monthly_returns(daily, initial_cash)
            win_rate, profit_loss_ratio = _exit_statistics(realized_pnls)
            count = len(daily) - 1
            if count < 2:
                return Performance(
                    None, None, None, None, win_rate, profit_loss_ratio, monthly_returns
                )

            volatility, sharpe_ratio = _daily_risk(daily, annual_risk_free_rate)
            initial_equity = daily[0].equity
            annualized_return = (
                (daily[-1].equity / initial_equity) ** (_SESSIONS_PER_YEAR / count) - 1
                if initial_equity
                else None
            )
            calmar_ratio = (
                annualized_return / max_drawdown
                if annualized_return is not None and max_drawdown
                else None
            )
            return Performance(
                annualized_return,
                volatility,
                sharpe_ratio,
                calmar_ratio,
                win_rate,
                profit_loss_ratio,
                monthly_returns,
            )
    except DecimalException as exc:
        raise BacktestError("performance exceeds the supported Decimal range") from exc
