from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from typing import cast

import pytest

from quantpilot.data.contracts import (
    Adjustment,
    DailyBarsRequest,
    DailyBarsResult,
    DateRange,
    Market,
    OHLCVBar,
    StockSymbol,
)
from quantpilot.data.quality import assess_quality, compare_results, revalidate_result
from quantpilot.errors import DataValidationError


def _result() -> DailyBarsResult:
    symbol = StockSymbol("600000", Market.SH)
    request = DailyBarsRequest(symbol, DateRange(date(2024, 1, 2), date(2024, 1, 7)))
    bar = OHLCVBar(
        symbol,
        date(2024, 1, 2),
        Decimal("10"),
        Decimal("12"),
        Decimal("9"),
        Decimal("11"),
        100,
        Decimal("1100"),
    )
    return DailyBarsResult(request, (bar,), "synthetic-test", True)


def test_revalidate_reconstructs_all_nested_contracts() -> None:
    result = _result()
    validated = revalidate_result(result)
    assert validated == result and validated is not result
    assert validated.request is not result.request
    assert validated.request.symbol is not result.request.symbol
    assert validated.request.date_range is not result.request.date_range
    assert validated.bars[0] is not result.bars[0]
    assert validated.bars[0].symbol is not result.bars[0].symbol


@pytest.mark.parametrize(
    ("target", "field", "value"),
    [
        ("result", "request", {}),
        ("result", "bars", []),
        ("result", "bars", ({},)),
        ("result", "provider", " "),
        ("result", "is_synthetic", 1),
        ("request", "symbol", "600000.SH"),
        ("request", "date_range", (date(2024, 1, 2), date(2024, 1, 7))),
        ("request", "adjustment", "none"),
        ("range", "start", datetime(2024, 1, 2)),
        ("range", "end", date(2024, 1, 1)),
        ("symbol", "market", "SH"),
        ("symbol", "code", "invalid"),
        ("bar", "symbol", {}),
        ("bar", "close", Decimal("NaN")),
        ("bar", "volume", True),
        ("bar", "amount", Decimal("-1")),
        ("bar", "trade_date", date(2024, 1, 8)),
    ],
)
def test_all_entry_points_reject_bypassed_frozen_contracts(
    target: str, field: str, value: object
) -> None:
    result = _result()
    targets = {
        "result": result,
        "request": result.request,
        "range": result.request.date_range,
        "symbol": result.request.symbol,
        "bar": result.bars[0],
    }
    object.__setattr__(targets[target], field, value)
    for operation in (
        lambda: revalidate_result(result),
        lambda: assess_quality(result),
        lambda: compare_results(_result(), result),
        lambda: compare_results(result, _result()),
    ):
        with pytest.raises(DataValidationError):
            operation()


def test_revalidate_rejects_untyped_outer_input() -> None:
    with pytest.raises(DataValidationError, match="DailyBarsResult"):
        revalidate_result(cast(DailyBarsResult, {}))


def test_revalidate_checks_separate_bar_symbol_and_cross_row_invariants() -> None:
    result = _result()
    separate_symbol = StockSymbol("600000", Market.SH)
    object.__setattr__(result.bars[0], "symbol", separate_symbol)
    object.__setattr__(separate_symbol, "code", "bad")
    with pytest.raises(DataValidationError, match="six ASCII digits"):
        revalidate_result(result)
    for bars in (
        (_result().bars[0], _result().bars[0]),
        (replace(_result().bars[0], trade_date=date(2024, 1, 3)), _result().bars[0]),
    ):
        result = _result()
        object.__setattr__(result, "bars", bars)
        with pytest.raises(DataValidationError, match="unique and in ascending order"):
            revalidate_result(result)


@pytest.mark.parametrize(
    ("field", "value"),
    [("volume", 101), ("amount", None), ("amount", Decimal("1101"))],
)
def test_comparison_includes_volume_and_optional_amount(field: str, value: object) -> None:
    original = _result()
    bar = original.bars[0]
    if field == "volume":
        changed_bar = replace(bar, volume=cast(int, value))
    else:
        changed_bar = replace(bar, amount=cast(Decimal | None, value))
    report = compare_results(original, replace(original, bars=(changed_bar,)))
    assert report.changed_dates == (bar.trade_date,) and report.changed


def test_comparison_uses_decimal_values_without_inventing_precision() -> None:
    original = _result()
    same_value = replace(original.bars[0], close=Decimal("11.000"))
    assert not compare_results(original, replace(original, bars=(same_value,))).changed


def test_quality_preserves_gaps_zero_volume_missing_amount_and_weekends() -> None:
    original = _result()
    bar = original.bars[0]
    result = replace(
        original,
        bars=(replace(bar, volume=0, amount=None), replace(bar, trade_date=date(2024, 1, 7))),
    )
    report = assess_quality(result)
    assert report.row_count == 2
    assert report.first_date == date(2024, 1, 2)
    assert report.last_date == date(2024, 1, 7)
    assert {issue.code: issue.dates for issue in report.warnings} == {
        "zero_volume": (date(2024, 1, 2),),
        "missing_amount": (date(2024, 1, 2),),
    }
    assert any("calendar" in unknown for unknown in report.unknowns)
    assert result.bars[0].volume == 0 and result.bars[0].amount is None
    assert len(result.bars) == 2


def test_empty_result_is_valid_but_does_not_establish_completeness() -> None:
    report = assess_quality(replace(_result(), bars=()))
    assert report.row_count == 0
    assert report.first_date is None and report.last_date is None
    assert report.warnings == () and report.unknowns


def test_comparison_reports_added_removed_changed_dates_without_mutation() -> None:
    original = _result()
    bar = original.bars[0]
    previous = replace(original, bars=(bar, replace(bar, trade_date=date(2024, 1, 3))))
    current = replace(
        original,
        bars=(replace(bar, close=Decimal("10.5")), replace(bar, trade_date=date(2024, 1, 4))),
    )
    report = compare_results(previous, current)
    assert report.added_dates == (date(2024, 1, 4),)
    assert report.removed_dates == (date(2024, 1, 3),)
    assert report.changed_dates == (date(2024, 1, 2),)
    assert report.changed and not report.adjustment_snapshot_changed
    assert previous.bars[0].close == Decimal("11")
    assert not compare_results(previous, previous).changed


@pytest.mark.parametrize("adjustment", [Adjustment.QFQ, Adjustment.HFQ])
def test_snapshot_change_is_reported_even_if_daily_values_are_equal(
    adjustment: Adjustment,
) -> None:
    original = _result()
    before = replace(
        original,
        request=replace(original.request, adjustment=adjustment),
        adjustment_as_of=date(2024, 1, 8),
    )
    after = replace(before, adjustment_as_of=date(2024, 1, 9))
    report = compare_results(before, after)
    assert report.changed and report.adjustment_snapshot_changed
    assert report.changed_dates == ()
    assert report.previous_adjustment_as_of == date(2024, 1, 8)
    assert report.current_adjustment_as_of == date(2024, 1, 9)


@pytest.mark.parametrize("field", ["request", "provider", "is_synthetic"])
def test_comparison_rejects_different_identity(field: str) -> None:
    original = _result()
    if field == "request":
        other = replace(
            original,
            request=replace(
                original.request,
                date_range=DateRange(
                    date(2024, 1, 2),
                    date(2024, 1, 8),
                ),
            ),
        )
    elif field == "provider":
        other = replace(original, provider="other")
    else:
        other = replace(original, is_synthetic=False)
    with pytest.raises(DataValidationError, match="identical"):
        compare_results(original, other)
