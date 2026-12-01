"""Fixed, self-authored screening examples with deliberate gaps in calendar dates."""

from datetime import date, timedelta
from decimal import Decimal

from quantpilot.data.contracts import OHLCVBar, StockSymbol
from quantpilot.screener.inputs import SyntheticBarVersion, SyntheticPool, exchange_close

DEMO_SCREEN_DATE = date(2026, 4, 30)
DEMO_CUTOFF = exchange_close(DEMO_SCREEN_DATE) + timedelta(hours=1)


def make_demo_pool() -> SyntheticPool:
    """Build six artificial histories covering all three screening outcomes."""
    symbols = tuple(StockSymbol.parse(f"{number:06d}.SZ") for number in range(1, 7))
    dates = tuple(DEMO_SCREEN_DATE - timedelta(days=2 * offset) for offset in range(20, -1, -1))
    amounts = tuple(Decimal(amount) for amount in (25, 0, *range(150, 1951, 100)))
    versions: list[SyntheticBarVersion] = []
    for symbol in symbols:
        for index, (day, default_amount) in enumerate(zip(dates, amounts, strict=True)):
            if symbol.code == "000004" and index < 2:
                continue
            on_screen_date = day == DEMO_SCREEN_DATE
            close = Decimal(12 if on_screen_date and symbol.code != "000002" else 10)
            amount: Decimal | None = default_amount
            if symbol.code == "000003":
                amount = Decimal(0)
            elif symbol.code == "000006" and index == 10:
                amount = None
            hours_after_close = 2 if on_screen_date and symbol.code == "000005" else 1
            available_at = exchange_close(day) + timedelta(hours=hours_after_close)
            bar = OHLCVBar(
                symbol, day, close, close, close, close, 0 if amount == 0 else 100, amount
            )
            versions.append(SyntheticBarVersion.create(bar, available_at))
    return SyntheticPool(symbols, tuple(sorted(versions, key=lambda item: item.snapshot.sealed_at)))
