from dataclasses import FrozenInstanceError, replace
from datetime import date, datetime
from decimal import Decimal
from typing import cast

import pytest

from quantpilot.data import (
    Adjustment,
    DailyBarsProvider,
    DailyBarsRequest,
    DailyBarsResult,
    DateRange,
    Market,
    OHLCVBar,
    StockSymbol,
    SyntheticDailyBarsProvider,
)
from quantpilot.errors import DataFetchError, DataValidationError

_START = date(2024, 1, 2)
_END = date(2024, 1, 5)
_SYMBOL = StockSymbol("600000", Market.SH)
_REQUEST = DailyBarsRequest(_SYMBOL, DateRange(_START, _END))
_BAR = OHLCVBar(
    _SYMBOL,
    _START,
    Decimal("10.00"),
    Decimal("10.30"),
    Decimal("9.90"),
    Decimal("10.20"),
    3000,
)


def test_symbol_requires_explicit_market_and_preserves_leading_zeroes() -> None:
    symbol = StockSymbol.parse("000001.SZ")
    assert symbol.code == "000001"
    assert symbol.market is Market.SZ
    assert str(symbol) == "000001.SZ"
    assert StockSymbol.parse("600000.BJ").market is Market.BJ
    with pytest.raises(DataValidationError, match="explicitly specified"):
        StockSymbol("600000", cast(Market, "SH"))


@pytest.mark.parametrize("value", ["600000", "６０００００.SH", "600000.sh", "600000.SH\n"])
def test_symbol_rejects_noncanonical_forms(value: str) -> None:
    with pytest.raises(DataValidationError, match="CODE.MARKET"):
        StockSymbol.parse(value)


def test_date_range_rejects_reversed_bounds_and_datetimes() -> None:
    with pytest.raises(DataValidationError, match="after end"):
        DateRange(_END, _START)
    with pytest.raises(DataValidationError, match="without a time"):
        DateRange(datetime(2024, 1, 2), _END)
    with pytest.raises(DataValidationError, match="without a time"):
        replace(_BAR, trade_date=datetime(2024, 1, 2))


@pytest.mark.parametrize(
    "price", [Decimal("0"), Decimal("-1"), Decimal("NaN"), Decimal("sNaN"), Decimal("Infinity")]
)
def test_bar_rejects_nonpositive_or_nonfinite_prices(price: Decimal) -> None:
    with pytest.raises(DataValidationError, match="finite, positive Decimal"):
        replace(_BAR, close=price)


def test_bar_rejects_out_of_bounds_prices() -> None:
    with pytest.raises(DataValidationError, match="must bound"):
        replace(_BAR, high=Decimal("10.10"))
    with pytest.raises(DataValidationError, match="must bound"):
        replace(_BAR, low=Decimal("10.10"))


@pytest.mark.parametrize("volume", [True, -1, Decimal("3.0")])
def test_bar_rejects_invalid_volume(volume: object) -> None:
    with pytest.raises(DataValidationError, match="nonnegative integer"):
        replace(_BAR, volume=cast(int, volume))


@pytest.mark.parametrize("amount", [Decimal("-1"), Decimal("NaN"), 1.5])
def test_bar_rejects_invalid_amount(amount: object) -> None:
    with pytest.raises(DataValidationError, match="nonnegative Decimal"):
        replace(_BAR, amount=cast(Decimal, amount))


def test_bar_preserves_zero_volume_and_missing_amount() -> None:
    bar = replace(_BAR, volume=0)
    assert bar.volume == 0
    assert bar.amount is None


def test_request_requires_typed_fields() -> None:
    with pytest.raises(DataValidationError, match="must be a StockSymbol"):
        replace(_REQUEST, symbol=cast(StockSymbol, "600000.SH"))
    with pytest.raises(DataValidationError, match="must be a DateRange"):
        replace(_REQUEST, date_range=cast(DateRange, (_START, _END)))
    with pytest.raises(DataValidationError, match="must be an Adjustment"):
        replace(_REQUEST, adjustment=cast(Adjustment, "none"))


def test_result_preserves_inclusive_bounds_and_gaps() -> None:
    last = replace(_BAR, trade_date=_END)
    result = DailyBarsResult(_REQUEST, (_BAR, last), "test")
    assert result.bars == (_BAR, last)
    assert DailyBarsResult(_REQUEST, (), "test").bars == ()
    with pytest.raises(FrozenInstanceError):
        result.bars = ()  # type: ignore[misc]


def test_result_requires_immutable_bars_and_typed_elements() -> None:
    with pytest.raises(DataValidationError, match="must be a tuple"):
        DailyBarsResult(_REQUEST, cast(tuple[OHLCVBar, ...], [_BAR]), "test")
    with pytest.raises(DataValidationError, match="only OHLCVBar values"):
        DailyBarsResult(_REQUEST, (cast(OHLCVBar, {}),), "test")


def test_result_requires_valid_provenance() -> None:
    with pytest.raises(DataValidationError, match="must be a DailyBarsRequest"):
        DailyBarsResult(cast(DailyBarsRequest, {}), (), "test")
    with pytest.raises(DataValidationError, match="nonblank identifier"):
        DailyBarsResult(_REQUEST, (), " \t")
    with pytest.raises(DataValidationError, match="is_synthetic must be a bool"):
        DailyBarsResult(_REQUEST, (), "test", is_synthetic=cast(bool, "false"))


@pytest.mark.parametrize(
    ("bars", "message"),
    [
        ((_BAR, _BAR), "unique and in ascending order"),
        ((replace(_BAR, trade_date=_END), _BAR), "unique and in ascending order"),
        ((replace(_BAR, trade_date=date(2024, 1, 6)),), "outside the requested range"),
        ((replace(_BAR, symbol=StockSymbol("600000", Market.SZ)),), "does not match"),
    ],
)
def test_result_rejects_inconsistent_bars(bars: tuple[OHLCVBar, ...], message: str) -> None:
    with pytest.raises(DataValidationError, match=message):
        DailyBarsResult(_REQUEST, bars, "test")


@pytest.mark.parametrize("adjustment", [Adjustment.QFQ, Adjustment.HFQ])
def test_adjusted_result_requires_date_of_factor_snapshot(adjustment: Adjustment) -> None:
    request = replace(_REQUEST, adjustment=adjustment)
    with pytest.raises(DataValidationError, match="require adjustment_as_of"):
        DailyBarsResult(request, (), "test")
    with pytest.raises(DataValidationError, match="without a time"):
        DailyBarsResult(request, (), "test", adjustment_as_of=datetime(2024, 1, 8))
    as_of = date(2024, 1, 8)
    assert DailyBarsResult(request, (), "test", adjustment_as_of=as_of).adjustment_as_of == as_of


def test_unadjusted_result_cannot_claim_factor_snapshot() -> None:
    with pytest.raises(DataValidationError, match="omit adjustment_as_of"):
        DailyBarsResult(_REQUEST, (), "test", adjustment_as_of=_END)


def test_synthetic_provider_exposes_fixture_and_never_fills_its_gap() -> None:
    provider: DailyBarsProvider = SyntheticDailyBarsProvider()
    result = provider.fetch_daily(_REQUEST)
    assert result.request == _REQUEST
    assert result.is_synthetic
    assert result.provider == "synthetic-fixture"
    assert [bar.trade_date for bar in result.bars] == [_START, date(2024, 1, 4), _END]
    assert result.bars[1].amount is None
    assert result.bars[2].volume == 0 and result.bars[2].amount == Decimal("0")
    gap = date(2024, 1, 3)
    assert provider.fetch_daily(replace(_REQUEST, date_range=DateRange(gap, gap))).bars == ()


def test_synthetic_provider_rejects_invalid_request_type() -> None:
    with pytest.raises(DataValidationError, match="must be a DailyBarsRequest"):
        SyntheticDailyBarsProvider().fetch_daily(cast(DailyBarsRequest, {}))


@pytest.mark.parametrize(
    "request_value",
    [
        replace(_REQUEST, date_range=DateRange(_START, date(2024, 1, 6))),
        replace(_REQUEST, symbol=StockSymbol("000001", Market.SZ)),
        replace(_REQUEST, adjustment=Adjustment.QFQ),
    ],
)
def test_synthetic_provider_rejects_outside_fixture(request_value: DailyBarsRequest) -> None:
    with pytest.raises(DataFetchError, match="synthetic fixture supports only"):
        SyntheticDailyBarsProvider().fetch_daily(request_value)
