"""Small hand-checkable synthetic fixtures, unrelated to the M5 price generator."""

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from quantpilot.backtest.contracts import CostSpec, Intent, RiskSpec, Side
from quantpilot.data.contracts import (
    DailyBarsRequest,
    DailyBarsResult,
    DateRange,
    OHLCVBar,
    StockSymbol,
)
from quantpilot.research.contracts import ResearchSource

D = Decimal
FREE = CostSpec(D(0), D(0), D(0), D(0), D(0), D(0))
UNLIMITED = RiskSpec(D(1), D(1), D(0), D("1e22"), 4)
DAY = date(2020, 1, 1)
SYMBOL = "000000.SH"


def source(prices=("10", "12", "11", "14"), *, symbol=SYMBOL, offset=0):
    sym = StockSymbol.parse(symbol)
    bars = tuple(
        OHLCVBar(sym, DAY + timedelta(days=offset + 2 * i), D(p), D(p), D(p), D(p), 100)
        for i, p in enumerate(prices)
    )
    return ResearchSource(
        DailyBarsResult(
            DailyBarsRequest(sym, DateRange(bars[0].trade_date, bars[-1].trade_date)),
            bars,
            "synthetic-hand-ledger",
            True,
        )
    )


@dataclass(frozen=True)
class Schedule:
    actions: tuple[tuple[int, Side, int], ...]

    @property
    def identity(self):
        return {"kind": "synthetic-test-schedule", "actions": self.actions}

    def decide(self, context):
        for index, side, quantity in self.actions:
            if len(context.history) == index:
                return Intent(side, quantity, "predeclared_test_action")
        return None
