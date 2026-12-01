"""Offline conversion checks using explicitly synthetic inputs, never market requests."""

import json
from collections.abc import Mapping
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal, localcontext
from pathlib import Path
from typing import cast

import pytest

from quantpilot.data import Adjustment, DailyBarsRequest, DateRange, Market, StockSymbol
from quantpilot.data.providers.akshare import RawDailyBars, normalize_daily_records
from quantpilot.errors import DataFetchError, DataValidationError

_REQUEST = DailyBarsRequest(
    StockSymbol("600000", Market.SH), DateRange(date(2024, 1, 2), date(2024, 1, 5))
)
_COLUMNS = ("日期", "股票代码", "开盘", "收盘", "最高", "最低", "成交量", "成交额")
_FIXTURE = Path(__file__).parent / "fixtures" / "akshare_daily" / "synthetic_unadjusted.json"


def _row(**changes: object) -> dict[str, object]:
    """Build a synthetic row; values do not describe any security's real trading."""
    row: dict[str, object] = {
        "日期": "2024-01-02",
        "股票代码": "600000",
        "开盘": "10.00",
        "收盘": "10.20",
        "最高": "10.30",
        "最低": "9.90",
        "成交量": "12.34",
        "成交额": "12345.67",
    }
    row.update(changes)
    return row


def _payload(*rows: Mapping[str, object]) -> RawDailyBars:
    return RawDailyBars(
        columns=_COLUMNS, records=tuple(rows), source_code="600000", source_market=1
    )


def test_synthetic_fixture_converts_units_filters_closed_range_and_preserves_gaps() -> None:
    fixture = json.loads(_FIXTURE.read_text(encoding="utf-8"))
    assert fixture["is_synthetic"] is True
    payload = RawDailyBars(
        columns=tuple(fixture["columns"]),
        records=tuple(fixture["records"]),
        source_code=fixture["source_code"],
        source_market=fixture["source_market"],
    )
    result = normalize_daily_records(_REQUEST, payload)
    assert result.request == _REQUEST
    assert result.provider == "akshare-eastmoney"
    assert result.adjustment_as_of is None
    assert [bar.trade_date for bar in result.bars] == [
        date(2024, 1, 2),
        date(2024, 1, 4),
        date(2024, 1, 5),
    ]
    assert [bar.volume for bar in result.bars] == [1234, 0, 1]
    assert result.bars[0].amount == Decimal("12345.6700")
    assert result.bars[0].open == Decimal("10.00")
    assert result.bars[1].amount == Decimal("0")
    assert all(bar.symbol == _REQUEST.symbol for bar in result.bars)


def test_single_day_closed_range_returns_exact_day() -> None:
    request = replace(_REQUEST, date_range=DateRange(date(2024, 1, 2), date(2024, 1, 2)))
    result = normalize_daily_records(request, _payload(_row(), _row(日期="2024-01-03")))
    assert len(result.bars) == 1
    assert result.bars[0].trade_date == request.date_range.start


def test_valid_schema_and_source_identity_allow_empty_records() -> None:
    assert normalize_daily_records(_REQUEST, _payload()).bars == ()


@pytest.mark.parametrize(
    ("code", "market", "source_market"),
    [
        ("600000", Market.SH, 1),
        ("000001", Market.SZ, 0),
        ("300750", Market.SZ, 0),
        ("688981", Market.SH, 1),
    ],
)
def test_explicit_exchange_and_leading_zero_code_survive_conversion(
    code: str, market: Market, source_market: int
) -> None:
    request = replace(_REQUEST, symbol=StockSymbol(code, market))
    payload = replace(_payload(_row(股票代码=code)), source_code=code, source_market=source_market)
    result = normalize_daily_records(request, payload)
    assert result.bars[0].symbol == request.symbol
    assert result.bars[0].symbol.code == code


def test_valid_rows_outside_window_can_produce_empty_result() -> None:
    assert normalize_daily_records(_REQUEST, _payload(_row(日期="2024-01-08"))).bars == ()


def test_date_objects_and_numeric_types_preserve_decimal_values() -> None:
    row = _row(日期=date(2024, 1, 2), 开盘=10, 收盘=10.2, 最高=Decimal("10.3"), 成交量=1.25)
    result = normalize_daily_records(_REQUEST, _payload(row))
    assert result.bars[0].close == Decimal("10.2")
    assert result.bars[0].volume == 125


def test_volume_conversion_is_exact_even_under_low_decimal_context_precision() -> None:
    with localcontext() as context:
        context.prec = 6
        result = normalize_daily_records(_REQUEST, _payload(_row(成交量="12345.67")))
    assert result.bars[0].volume == 1234567


@pytest.mark.parametrize("column", _COLUMNS)
def test_required_schema_columns_are_checked_even_without_rows(column: str) -> None:
    payload = replace(_payload(), columns=tuple(name for name in _COLUMNS if name != column))
    with pytest.raises(DataValidationError):
        normalize_daily_records(_REQUEST, payload)


def test_duplicate_schema_column_is_rejected() -> None:
    with pytest.raises(DataValidationError):
        normalize_daily_records(_REQUEST, replace(_payload(), columns=_COLUMNS + ("日期",)))


@pytest.mark.parametrize("column", _COLUMNS)
def test_row_must_contain_every_required_value(column: str) -> None:
    row = _row()
    del row[column]
    with pytest.raises(DataValidationError):
        normalize_daily_records(_REQUEST, _payload(row))


@pytest.mark.parametrize("value", [None, True, "-", "", float("nan"), float("inf"), "NaN", "0"])
def test_required_prices_reject_missing_boolean_nonfinite_and_zero(value: object) -> None:
    with pytest.raises(DataValidationError):
        normalize_daily_records(_REQUEST, _payload(_row(开盘=value)))


@pytest.mark.parametrize("change", [{"最高": "10.10"}, {"最低": "10.01"}])
def test_ohlc_bounds_are_validated(change: dict[str, object]) -> None:
    with pytest.raises(DataValidationError):
        normalize_daily_records(_REQUEST, _payload(_row(**change)))


@pytest.mark.parametrize("value", [None, True, "-1", "0.001", "NaN", "Infinity", float("nan")])
def test_volume_rejects_invalid_values_and_fractional_shares(value: object) -> None:
    with pytest.raises(DataValidationError):
        normalize_daily_records(_REQUEST, _payload(_row(成交量=value)))


@pytest.mark.parametrize("value", [None, True, "-", "", "-0.01", "NaN", "Infinity"])
def test_required_amount_rejects_missing_boolean_negative_and_nonfinite(value: object) -> None:
    with pytest.raises(DataValidationError):
        normalize_daily_records(_REQUEST, _payload(_row(成交额=value)))


@pytest.mark.parametrize(
    "value",
    [datetime(2024, 1, 2), "2024-01-02T00:00:00", "20240102", "2024-02-30", None, True],
)
def test_dates_require_real_pure_dates(value: object) -> None:
    with pytest.raises(DataValidationError):
        normalize_daily_records(_REQUEST, _payload(_row(日期=value)))


@pytest.mark.parametrize("value", ["000001", "600000.SH", 600000, None])
def test_row_security_code_is_strict_and_must_match(value: object) -> None:
    with pytest.raises(DataValidationError):
        normalize_daily_records(_REQUEST, _payload(_row(股票代码=value)))


@pytest.mark.parametrize("source_code", ["000001", "600000.SH", 600000, None])
def test_raw_source_code_is_checked_even_for_empty_payload(source_code: object) -> None:
    payload = replace(_payload(), source_code=cast(str, source_code))
    with pytest.raises(DataValidationError):
        normalize_daily_records(_REQUEST, payload)


@pytest.mark.parametrize("source_market", [0, True, "1", None, 2])
def test_raw_source_market_must_match_explicit_exchange(source_market: object) -> None:
    payload = replace(_payload(), source_market=cast(int, source_market))
    with pytest.raises(DataValidationError):
        normalize_daily_records(_REQUEST, payload)


@pytest.mark.parametrize(
    "rows",
    [(_row(), _row()), (_row(日期="2024-01-03"), _row())],
)
def test_duplicate_and_descending_rows_fail_instead_of_being_repaired(
    rows: tuple[Mapping[str, object], ...],
) -> None:
    with pytest.raises(DataValidationError):
        normalize_daily_records(_REQUEST, _payload(*rows))


@pytest.mark.parametrize("change", [{"开盘": None}, {"股票代码": "000001"}, {"成交量": "0.001"}])
def test_bad_rows_outside_window_are_validated_before_filtering(change: dict[str, object]) -> None:
    with pytest.raises(DataValidationError):
        normalize_daily_records(_REQUEST, _payload(_row(日期="2023-12-29", **change), _row()))


def test_duplicate_dates_outside_window_are_not_hidden_by_filtering() -> None:
    with pytest.raises(DataValidationError):
        normalize_daily_records(
            _REQUEST, _payload(_row(日期="2024-01-08"), _row(日期="2024-01-08"))
        )


@pytest.mark.parametrize("records", [None, [None], (None,)])
def test_missing_or_nonmapping_records_are_rejected(records: object) -> None:
    payload = replace(_payload(), records=cast(tuple[Mapping[str, object], ...], records))
    with pytest.raises(DataValidationError):
        normalize_daily_records(_REQUEST, payload)


def test_invalid_request_and_payload_types_raise_contract_errors() -> None:
    with pytest.raises(DataValidationError):
        normalize_daily_records(cast(DailyBarsRequest, {}), _payload())
    with pytest.raises(DataValidationError):
        normalize_daily_records(_REQUEST, cast(RawDailyBars, {}))


@pytest.mark.parametrize("adjustment", [Adjustment.QFQ, Adjustment.HFQ])
def test_adjusted_requests_cannot_claim_unsupported_factor_snapshot(adjustment: Adjustment) -> None:
    with pytest.raises(DataFetchError):
        normalize_daily_records(replace(_REQUEST, adjustment=adjustment), _payload())
