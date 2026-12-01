"""Self-authored AKShare-shaped responses and their declared synthetic receipt times."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import ClassVar

from quantpilot.data.contracts import DailyBarsRequest, DailyBarsResult, DateRange, StockSymbol
from quantpilot.data.providers.akshare import REQUIRED_COLUMNS, RawDailyBars, _parse_daily_records
from quantpilot.errors import DataValidationError
from quantpilot.screener.inputs import (
    AKSHARE_FIXTURE_SOURCE_ID,
    SyntheticBarVersion,
    SyntheticPool,
    exchange_close,
)

_DAY = date(2026, 4, 30)


@dataclass(frozen=True, slots=True)
class _SyntheticResponse(RawDailyBars):
    """Explicitly self-authored adapter input, with audited-envelope shape and identity."""

    is_synthetic: ClassVar[bool] = True
    source_id: ClassVar[str] = AKSHARE_FIXTURE_SOURCE_ID


def _fixture_result(request: DailyBarsRequest, payload: _SyntheticResponse) -> DailyBarsResult:
    """Bind the private fixture records to a synthetic result at normalization."""
    if not isinstance(payload, _SyntheticResponse):
        raise DataValidationError("fixture requires an explicitly synthetic response")
    return DailyBarsResult(
        request,
        _parse_daily_records(request, payload),
        AKSHARE_FIXTURE_SOURCE_ID,
        is_synthetic=True,
    )


def _response(
    symbol: StockSymbol, dates_and_closes: tuple[tuple[date, str], ...]
) -> _SyntheticResponse:
    records = tuple(
        {
            "日期": day.isoformat(),
            "股票代码": symbol.code,
            "开盘": close,
            "收盘": close,
            "最高": close,
            "最低": close,
            "成交量": "1.25",
            "成交额": "1000.00",
        }
        for day, close in dates_and_closes
    )
    return _SyntheticResponse(
        REQUIRED_COLUMNS, records, symbol.code, 1 if symbol.market == "SH" else 0
    )


def _versioned_response(
    symbol: StockSymbol,
    rows: tuple[tuple[date, str], ...],
    received_at: datetime,
    available_at: datetime,
    sealed_at: datetime,
    previous: SyntheticBarVersion | None = None,
) -> tuple[SyntheticBarVersion, ...]:
    request = DailyBarsRequest(
        symbol, DateRange(rows[0][0], rows[-1][0]) if rows else DateRange(_DAY, _DAY)
    )
    result = _fixture_result(request, _response(symbol, rows))
    return tuple(
        SyntheticBarVersion._create(
            bar, available_at, result.provider, previous, received_at, sealed_at
        )
        for bar in result.bars
    )


def make_akshare_fixture() -> SyntheticPool:
    """Build the fixed offline adapter fixture from locally generated raw responses."""
    sh = StockSymbol.parse("600000.SH")
    sz = StockSymbol.parse("000001.SZ")
    empty = StockSymbol.parse("600001.SH")
    prior_dates = tuple(_DAY - timedelta(days=offset * 2) for offset in range(19, 0, -1))
    versions: list[SyntheticBarVersion] = []
    for day in prior_dates:
        received = exchange_close(day) + timedelta(minutes=40)
        available = received + timedelta(minutes=15)
        seal = available + timedelta(minutes=5)
        versions.extend(_versioned_response(sh, ((day, "10.00"),), received, available, seal))

    at_close = exchange_close(_DAY)
    receipt = at_close + timedelta(minutes=40)
    available = at_close + timedelta(minutes=55)
    sealed = at_close + timedelta(hours=1)
    (original,) = _versioned_response(sh, ((_DAY, "12.00"),), receipt, available, sealed)
    versions.append(original)

    # A separate response explicitly received this afternoon includes earlier SZ dates.
    # Their receipt metadata cannot be inferred from their economic dates.
    sz_rows = tuple((day, "10.00") for day in (*prior_dates[1:], _DAY))
    versions.extend(_versioned_response(sz, sz_rows, receipt, available, sealed))
    versions.extend(_versioned_response(empty, (), receipt, available, sealed))
    versions.extend(
        _versioned_response(
            sh,
            ((_DAY, "8.00"),),
            at_close + timedelta(minutes=105),
            at_close + timedelta(minutes=115),
            at_close + timedelta(hours=2),
            previous=original,
        )
    )
    return SyntheticPool((sz, sh, empty), tuple(versions), AKSHARE_FIXTURE_SOURCE_ID)
