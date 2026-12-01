"""Bounded, explicitly artificial research sequences, independent of market providers."""

import random
from datetime import date, timedelta
from decimal import Decimal, localcontext

from quantpilot.data.contracts import (
    DailyBarsRequest,
    DailyBarsResult,
    DateRange,
    OHLCVBar,
    StockSymbol,
)
from quantpilot.indicators.precision import indicator_context
from quantpilot.research.contracts import ResearchSource, ResearchValidationError

PATTERNS = ("noise", "rule", "regime", "flat", "extreme")


def synthetic_sources(
    pattern: str = "noise",
    *,
    observations: int = 360,
    seed: int = 20261113,
    symbols: int = 1,
) -> tuple[ResearchSource, ...]:
    """Generate prefix-stable artificial prices; irregular second symbol tests alignment."""
    if type(pattern) is not str or pattern not in PATTERNS:
        raise ResearchValidationError("unknown synthetic pattern")
    if type(observations) is not int or not 1 <= observations <= 5000:
        raise ResearchValidationError("observations must be 1..5000 per symbol")
    if type(seed) is not int or not 0 <= seed <= 2147483647:
        raise ResearchValidationError("seed must be a nonnegative 32-bit integer")
    if type(symbols) is not int or symbols not in (1, 2):
        raise ResearchValidationError("synthetic symbols must be 1 or 2")
    result: list[ResearchSource] = []
    for index in range(symbols):
        symbol = StockSymbol.parse(("000000.SH", "000000.SZ")[index])
        generator = random.Random(seed + index)
        bars: list[OHLCVBar] = []
        with localcontext(indicator_context()):
            close = Decimal(100 + index * 50)
            for i in range(observations):
                day = date(2020, 1, 1) + timedelta(days=2 * i + index * (1 + i // 7))
                if pattern == "noise":
                    change = Decimal(generator.randrange(-100, 101)) / 10000
                elif pattern == "rule":
                    # Persistent artificial direction is learnable from causal lag/indicators.
                    change = Decimal("0.004") if (i // 20) % 2 == 0 else Decimal("-0.004")
                elif pattern == "regime":
                    change = Decimal((3, -5, 1)[(i // 120) % 3]) / 1000
                elif pattern == "extreme":
                    change = (
                        Decimal(5)
                        if i % 80 == 40
                        else (Decimal("-0.8") if i % 80 == 41 else Decimal("0.001"))
                    )
                else:
                    change = Decimal(0)
                opening = close
                close = +(close * (1 + change))
                high = max(opening, close) * Decimal("1.001")
                low = min(opening, close) * Decimal("0.999")
                volume = 100000 + generator.randrange(10000)
                bars.append(OHLCVBar(symbol, day, opening, high, low, close, volume))
        request = DailyBarsRequest(symbol, DateRange(bars[0].trade_date, bars[-1].trade_date))
        result.append(
            ResearchSource(
                DailyBarsResult(
                    request,
                    tuple(bars),
                    f"synthetic-research-{pattern}-seed{seed + index}-v1",
                    True,
                )
            )
        )
    return tuple(result)
