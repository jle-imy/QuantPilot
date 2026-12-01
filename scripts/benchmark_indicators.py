"""Bounded synthetic indicator timing/memory baseline; no files or market requests."""

import json
import platform
import sys
import time
import tracemalloc
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from functools import partial
from typing import TypeVar

from quantpilot import __version__
from quantpilot.data.contracts import (
    DailyBarsRequest,
    DailyBarsResult,
    DateRange,
    OHLCVBar,
    StockSymbol,
)
from quantpilot.indicators.contracts import (
    EMAParameters,
    IndicatorName,
    IndicatorRequest,
    MACDParameters,
    MAParameters,
    RSIParameters,
)
from quantpilot.indicators.engine import calculate, calculate_many

_T = TypeVar("_T")
REQUESTS = (
    IndicatorRequest(IndicatorName.MA, MAParameters(20)),
    IndicatorRequest(IndicatorName.EMA, EMAParameters(12)),
    IndicatorRequest(IndicatorName.MACD, MACDParameters()),
    IndicatorRequest(IndicatorName.RSI, RSIParameters(14)),
)


def _measure(operation: Callable[[], _T]) -> tuple[_T, dict[str, float | int]]:
    tracemalloc.start()
    try:
        started = time.perf_counter()
        result = operation()
        elapsed = time.perf_counter() - started
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    return result, {"elapsed_seconds": elapsed, "peak_traced_bytes": peak}


def _data(count: int) -> DailyBarsResult:
    symbol = StockSymbol.parse("600000.SH")
    start = date(2000, 1, 1)
    days = tuple(start + timedelta(days=i * 2) for i in range(count))
    bars = tuple(
        OHLCVBar(symbol, day, price, price, price, price, 100 + index)
        for index, day in enumerate(days)
        for price in (Decimal(10 + (index * 7) % 23),)
    )
    return DailyBarsResult(
        DailyBarsRequest(symbol, DateRange(start, days[-1])),
        bars,
        "synthetic-indicator-benchmark",
        True,
    )


def main() -> int:
    """Print one measured run at each fixed size without storing the synthetic bars."""
    cases: list[dict[str, object]] = []
    started = datetime.now(UTC)
    for count in (100, 1000, 5000):
        data = _data(count)
        single: dict[str, object] = {}
        for request in REQUESTS:
            result, metrics = _measure(partial(calculate, data, request))
            if len(result.dates) != count or not result.input_metadata.is_synthetic:
                raise RuntimeError("indicator benchmark output failed identity/alignment check")
            single[request.name.value] = metrics
        results, batch = _measure(partial(calculate_many, data, REQUESTS))
        if len(results) != 4 or any(len(result.dates) != count for result in results):
            raise RuntimeError("indicator batch benchmark output did not align")
        cases.append({"rows": count, "single_indicator": single, "combined": batch})
    print(
        json.dumps(
            {
                "schema": "quantpilot.indicator-benchmark.v1",
                "is_synthetic": True,
                "started_at_utc": started.isoformat(),
                "finished_at_utc": datetime.now(UTC).isoformat(),
                "python": sys.version,
                "platform": platform.platform(),
                "quantpilot_version": __version__,
                "method": {
                    "input": "Synthetic positive prices and spaced dates; no market data.",
                    "parameters": "MA20, EMA12 FIRST, MACD12/26/9 FIRST, Wilder RSI14.",
                    "scope": "API validation, input hash and result construction; no display/I/O.",
                    "measurement": "One perf_counter/tracemalloc run; input generation excluded.",
                    "memory": "Python traced peak per operation, not process RSS.",
                    "limit": "Single-machine baseline, no throughput/market-wide guarantee.",
                },
                "cases": cases,
            },
            ensure_ascii=True,
            indent=2,
            allow_nan=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
