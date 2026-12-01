"""Deterministic stock-split and dividend example for the offline research workbench."""

from datetime import date, timedelta
from decimal import Decimal, localcontext

from quantpilot.backtest.ashare import CorporateAction
from quantpilot.data.contracts import OHLCVBar, StockSymbol
from quantpilot.indicators.precision import indicator_context
from quantpilot.screener.service import DailyHistory, ScreenDay

_START = date(2024, 1, 1)
_EX_INDEX = 71
_EX_DATE = _START + timedelta(days=2 * _EX_INDEX)


def corporate_action_demo() -> tuple[DailyHistory, tuple[CorporateAction, ...]]:
    """Show a growing series with a 2-for-1 split and CNY 0.20 dividend per old share."""
    symbol = StockSymbol.parse("600000.SH")
    action = CorporateAction(_EX_DATE, Decimal(2), Decimal("0.20"))
    rows = []
    with localcontext(indicator_context()):
        previous_close = Decimal("9.28")
        for i in range(120):
            day = _START + timedelta(days=2 * i)
            if i < 24:
                close_cents = 928 - 2 * i
            elif i < _EX_INDEX:
                # After a dip both default strategies enter before the 10.20 pre-event close.
                rebound = i - 24
                close_cents = 880 + 3 * rebound + rebound // 23
            else:
                close_cents = 501 + i - _EX_INDEX
            close = Decimal(close_cents).scaleb(-2)
            opening = Decimal("5.00") if i == _EX_INDEX else previous_close
            volume = 100_000
            bar = OHLCVBar(
                symbol,
                day,
                opening,
                max(opening, close) + Decimal("0.05"),
                min(opening, close) - Decimal("0.05"),
                close,
                volume,
                (opening + close) * volume / 2,
            )
            factor = Decimal(1) if i < _EX_INDEX else Decimal("2.04")
            rows.append(ScreenDay(day, bar.close, bar.amount, bar, factor))
            previous_close = close
    return DailyHistory(str(symbol), tuple(rows)), (action,)
