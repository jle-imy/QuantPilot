"""Public display serialization; disk caches use their separate versioned envelope."""

from quantpilot.data.contracts import DailyBarsResult
from quantpilot.data.quality import revalidate_result


def daily_result_as_dict(result: DailyBarsResult) -> dict[str, object]:
    """Expose normalized values without converting Decimal prices or amounts to floats."""
    result = revalidate_result(result)
    request = result.request
    return {
        "schema": "quantpilot.daily-bars.v1",
        "provider": result.provider,
        "is_synthetic": result.is_synthetic,
        "symbol": str(request.symbol),
        "start": request.date_range.start.isoformat(),
        "end": request.date_range.end.isoformat(),
        "adjustment": request.adjustment.value,
        "adjustment_as_of": result.adjustment_as_of.isoformat()
        if result.adjustment_as_of
        else None,
        "units": {"price": "CNY/share", "volume": "share", "amount": "CNY"},
        "bars": [
            {
                "date": bar.trade_date.isoformat(),
                "open": str(bar.open),
                "high": str(bar.high),
                "low": str(bar.low),
                "close": str(bar.close),
                "volume": bar.volume,
                "amount": str(bar.amount) if bar.amount is not None else None,
            }
            for bar in result.bars
        ],
    }
