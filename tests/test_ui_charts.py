"""Offline chart contracts: dates, units, precision and display-only cropping."""

from copy import deepcopy
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal

import pytest

from quantpilot.analysis_view import AnalysisSource, build_view
from quantpilot.data.contracts import (
    DailyBarsRequest,
    DailyBarsResult,
    DateRange,
    OHLCVBar,
    StockSymbol,
)
from quantpilot.errors import DataValidationError
from quantpilot.indicators.contracts import (
    EMAParameters,
    IndicatorName,
    IndicatorRequest,
    MACDParameters,
    MAParameters,
    RSIParameters,
)
from quantpilot.screener.service import DailyHistory, ScreenDay
from quantpilot.ui.charts import ChartDisplayError, build_charts, build_daily_trend, detail_rows


def _source(prices=("10.000", "11.000", "9.000", "9.000"), *, volume=100):
    symbol = StockSymbol.parse("000000.SH")
    days = (date(2024, 1, 1), date(2024, 1, 3), date(2024, 1, 7), date(2024, 1, 9))
    bars = tuple(
        OHLCVBar(
            symbol, day, Decimal(price), Decimal(price), Decimal(price), Decimal(price), volume
        )
        for day, price in zip(days, prices, strict=False)
    )
    return AnalysisSource(
        DailyBarsResult(
            DailyBarsRequest(symbol, DateRange(days[0], days[-1])),
            bars,
            "synthetic-chart-tests",
            True,
        )
    )


def _requests():
    return (
        IndicatorRequest(IndicatorName.MA, MAParameters(2)),
        IndicatorRequest(IndicatorName.EMA, EMAParameters(2)),
        IndicatorRequest(IndicatorName.MACD, MACDParameters(1, 2, 2)),
        IndicatorRequest(IndicatorName.RSI, RSIParameters(1)),
    )


def _view():
    return build_view(_source(), _requests())


def _trace(figure, name):
    return next(trace for trace in figure.data if trace.name == name)


def test_daily_trend_keeps_ma_history_and_turnover_units_at_cutoff():
    start = date(2026, 1, 1)
    rows = tuple(
        ScreenDay(start + timedelta(days=i), Decimal(i + 1), Decimal("123.4500")) for i in range(22)
    )
    rows = (
        *rows[:19],
        replace(rows[19], amount=None),
        replace(rows[20], amount=Decimal(0)),
        rows[21],
    )
    history = DailyHistory("601398.SH", rows)
    cutoff = rows[20].trade_date
    chart = build_daily_trend(history, cutoff, 2)
    close, average, turnover = chart.data
    assert close.x == ("2026-01-20", "2026-01-21") and close.y == (20, 21)
    assert average.y == (10.5, 11.5)
    assert turnover.y == (None, 0) and turnover.customdata == (None, "0")
    assert chart.layout.yaxis2.title.text == "成交额（元）"
    assert build_daily_trend(DailyHistory(history.code, rows[:-1]), cutoff, 2).data == chart.data
    warmup = build_daily_trend(history, rows[18].trade_date, 20)
    assert warmup.data[1].y == (None,) * 19 and warmup.data[2].customdata[-1] == "123.4500"


def test_ohlc_geometry_units_and_original_hover_values():
    source = _source(volume=12345)
    first = source.data.bars[0]
    first = replace(first, open=Decimal("9.200"), high=Decimal("11.300"), low=Decimal("8.100"))
    source = replace(source, data=replace(source.data, bars=(first, *source.data.bars[1:])))
    chart = build_charts(build_view(source, ())).price
    candle = chart.data[0]
    assert candle.type == "candlestick"
    assert tuple(candle.open) == (9.2, 11.0, 9.0, 9.0)
    assert candle.high[0] == 11.3
    assert candle.low[0] == 8.1
    assert candle.close[0] == 10.0
    assert "Open 9.200" in candle.hovertext[0]
    assert chart.data[1].y[0] == 12345
    assert chart.data[1].customdata[0] == "12345"
    assert chart.layout.yaxis.title.text == "CNY / share"
    assert chart.layout.yaxis2.title.text == "Shares"


def test_four_indicators_use_explicit_dates_and_preserve_original_text():
    view = _view()
    bundle = build_charts(view)
    rows = detail_rows(view)
    expected_dates = tuple(bar.trade_date.isoformat() for bar in view.source.data.bars)
    for result in view.indicators:
        for series in result.series:
            key = f"{result.request.name.value}.{series.name}"
            assert [row[key] for row in rows] == [
                None if value is None else str(value) for value in series.values
            ]
            if series.name in ("fast_ema", "slow_ema"):
                continue
            figure = (
                bundle.price
                if result.request.name in (IndicatorName.MA, IndicatorName.EMA)
                else bundle.macd
                if result.request.name is IndicatorName.MACD
                else bundle.rsi
            )
            trace = _trace(figure, key)
            assert tuple(trace.x) == expected_dates
            assert tuple(trace.customdata) == tuple(row[key] for row in rows)
            if trace.type == "scatter":
                assert trace.connectgaps is False
    assert rows[0]["close"] == "10.000"
    assert rows[0]["volume"] == "100"
    assert rows[0]["amount"] is None


def test_zero_is_not_warmup_and_histogram_is_not_doubled():
    view = _view()
    chart = build_charts(view)
    assert _trace(chart.price, "ma.ma").y[0] is None
    assert _trace(chart.macd, "macd.histogram").y[0] == 0
    assert _trace(chart.macd, "macd.dif").y[0] == 0
    histogram = view.indicators[2].series[-1]
    assert tuple(_trace(chart.macd, "macd.histogram").y) == tuple(
        float(value) for value in histogram.values
    )
    assert _trace(chart.rsi, "rsi.rsi").y[0] is None
    assert _trace(chart.rsi, "rsi.rsi").y[2] == 0


def test_crop_preserves_full_history_values_and_calendar_gaps():
    view = _view()
    full = build_charts(view)
    window = DateRange(date(2024, 1, 3), date(2024, 1, 7))
    cropped = build_charts(view, display_range=window)
    assert detail_rows(view, display_range=window) == detail_rows(view)[1:3]
    for before, after in zip(
        (full.price, full.macd, full.rsi), (cropped.price, cropped.macd, cropped.rsi), strict=True
    ):
        for trace in after.data:
            original = _trace(before, trace.name)
            assert tuple(trace.x) == ("2024-01-03", "2024-01-07")
            if trace.type == "candlestick":
                for field in ("open", "high", "low", "close"):
                    assert tuple(getattr(trace, field)) == tuple(getattr(original, field))[1:3]
            else:
                assert tuple(trace.y) == tuple(original.y)[1:3]
    assert _trace(cropped.price, "ma.ma").y[0] == 10.5


@pytest.mark.parametrize("empty_input", [True, False])
def test_empty_source_or_nonoverlapping_window_does_not_substitute_data(empty_input):
    source = _source(()) if empty_input else _source()
    view = build_view(source, _requests())
    window = DateRange(date(2025, 1, 1), date(2025, 1, 2))
    bundle = build_charts(view, display_range=window)
    assert detail_rows(view, display_range=window) == []
    for figure in (bundle.price, bundle.macd, bundle.rsi):
        assert all(len(trace.x) == 0 for trace in figure.data)


def test_overlay_switches_change_only_price_traces_and_leave_input_unchanged():
    view = _view()
    original = deepcopy(view)
    hidden = build_charts(view, show_ma=False, show_ema=False)
    assert len(hidden.price.data) == 2
    assert len(hidden.macd.data) == 3
    assert len(hidden.rsi.data) == 1
    detail_rows(view)
    assert view == original


@pytest.mark.parametrize("price", ["1E+1000", "1E-1000"])
def test_unrepresentable_price_rejected_without_losing_detail_text(price):
    view = build_view(_source((price,)), ())
    assert detail_rows(view)[0]["close"] == price
    with pytest.raises(ChartDisplayError, match="display range|underflows"):
        build_charts(view)


def test_nonfinite_mutated_input_is_rejected_before_any_cropping():
    view = _view()
    object.__setattr__(view.source.data.bars[0], "close", Decimal("NaN"))
    with pytest.raises(DataValidationError):
        build_charts(view, display_range=DateRange(date(2024, 1, 9), date(2024, 1, 9)))
    with pytest.raises(DataValidationError):
        detail_rows(view)


def test_float_conversion_rejects_collapsed_ohlc_relationship():
    source = _source(("10.00000000000000000001",))
    first = source.data.bars[0]
    first = replace(first, low=Decimal("10.00000000000000000000"))
    source = replace(source, data=replace(source.data, bars=(first,)))
    with pytest.raises(ChartDisplayError, match="OHLC geometry"):
        build_charts(build_view(source, ()))


def test_unrepresentable_share_count_is_rejected():
    view = build_view(_source(volume=10**1000), ())
    with pytest.raises(ChartDisplayError, match="volume"):
        build_charts(view)


def test_zero_shares_and_finite_price_approximation_remain_displayable():
    value = "10.00000000000000000001"
    view = build_view(_source((value,), volume=0), ())
    chart = build_charts(view)
    assert chart.price.data[0].close[0] == 10.0
    assert chart.price.data[1].y[0] == 0
    assert detail_rows(view)[0]["close"] == value
    assert detail_rows(view)[0]["volume"] == "0"


def test_mismatched_indicator_identity_or_dates_rejected_for_all_adapters():
    view = _view()
    other = build_view(_source(("20", "21", "22", "23")), _requests())
    object.__setattr__(view, "indicators", other.indicators)
    for adapter in (build_charts, detail_rows):
        with pytest.raises(DataValidationError):
            adapter(view)


def test_indicator_calendar_date_mismatch_is_rejected():
    view = _view()
    result = view.indicators[0]
    object.__setattr__(result, "dates", (date(2024, 1, 1), date(2024, 1, 2), *result.dates[2:]))
    with pytest.raises(DataValidationError):
        build_charts(view)


@pytest.mark.parametrize("value", ["1E+1000", "1E-1000"])
def test_finite_indicator_values_must_also_fit_display_range(value):
    view = _view()
    series = view.indicators[1].series[0]
    object.__setattr__(series, "values", tuple(Decimal(value) for _ in series.values))
    with pytest.raises(ChartDisplayError):
        build_charts(view)
    assert detail_rows(view)[0]["ema.ema"] == value


def test_no_indicator_results_produce_empty_indicator_figures():
    bundle = build_charts(build_view(_source(), ()))
    assert len(bundle.price.data) == 2
    assert len(bundle.macd.data) == 0
    assert len(bundle.rsi.data) == 0


def test_display_controls_are_validated():
    view = _view()
    with pytest.raises(DataValidationError):
        build_charts(view, show_ma="yes")
    with pytest.raises(DataValidationError):
        detail_rows(view, display_range="2024")
