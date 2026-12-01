"""A fixed, offline fixture for exercising the daily bar contract."""

from datetime import date
from decimal import Decimal

from quantpilot.data.contracts import (
    Adjustment,
    DailyBarsRequest,
    DailyBarsResult,
    DateRange,
    OHLCVBar,
    StockSymbol,
)
from quantpilot.errors import DataFetchError, DataValidationError

_SYMBOL = StockSymbol.parse("600000.SH")
_COVERAGE = DateRange(date(2024, 1, 2), date(2024, 1, 5))
_BARS = (
    OHLCVBar(
        _SYMBOL,
        date(2024, 1, 2),
        Decimal("10.00"),
        Decimal("10.30"),
        Decimal("9.90"),
        Decimal("10.20"),
        3000,
        Decimal("30500.00"),
    ),
    OHLCVBar(
        _SYMBOL,
        date(2024, 1, 4),
        Decimal("10.20"),
        Decimal("10.50"),
        Decimal("10.10"),
        Decimal("10.40"),
        4200,
    ),
    OHLCVBar(
        _SYMBOL,
        date(2024, 1, 5),
        Decimal("10.40"),
        Decimal("10.40"),
        Decimal("10.40"),
        Decimal("10.40"),
        0,
        Decimal("0.00"),
    ),
)


class SyntheticDailyBarsProvider:
    """Serve only the unadjusted 600000.SH fixture within 2024-01-02 to 2024-01-05."""

    def fetch_daily(self, request: DailyBarsRequest) -> DailyBarsResult:
        if not isinstance(request, DailyBarsRequest):
            raise DataValidationError("synthetic provider request must be a DailyBarsRequest")
        start, end = request.date_range.start, request.date_range.end
        if (
            request.symbol != _SYMBOL
            or request.adjustment is not Adjustment.NONE
            or not _COVERAGE.start <= start <= end <= _COVERAGE.end
        ):
            raise DataFetchError(
                "synthetic fixture supports only unadjusted 600000.SH "
                "within 2024-01-02 through 2024-01-05"
            )
        return DailyBarsResult(
            request=request,
            bars=tuple(bar for bar in _BARS if start <= bar.trade_date <= end),
            provider="synthetic-fixture",
            is_synthetic=True,
        )
