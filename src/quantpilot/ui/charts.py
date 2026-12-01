"""Read-only Plotly adaptation of validated, full-history analysis snapshots.

Charts use finite approximate floats; detail rows and hover text retain source Decimal text.
Plotly has no bundled type information, so only its imports suppress import-untyped.
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, DecimalException, localcontext
from importlib import import_module
from math import isfinite
from typing import TYPE_CHECKING, TypeAlias

import plotly.graph_objects as go  # type: ignore[import-untyped]
from plotly.subplots import make_subplots  # type: ignore[import-untyped]

from quantpilot.analysis_view import AnalysisView, validate_view
from quantpilot.backtest.performance import Performance
from quantpilot.backtest.single_stock import SingleStockResult
from quantpilot.data.contracts import DateRange, OHLCVBar
from quantpilot.errors import DataValidationError
from quantpilot.indicators.algorithms import ma
from quantpilot.indicators.contracts import IndicatorName, IndicatorResult, IndicatorSeries
from quantpilot.indicators.precision import indicator_context
from quantpilot.screener.service import WINDOW, DailyHistory

if TYPE_CHECKING:
    from quantpilot.backtest.rotation import RotationResult

# Streamlit may be importing pandas on another thread. Plotly probes sys.modules without
# the import lock and can see a half-initialized Series/Index. Wait before creating figures.
import_module("pandas")

DetailRow: TypeAlias = dict[str, str | None]
_UP = "#c64c58"
_DOWN = "#19856b"
_TEAL = "#007f89"
_AMBER = "#b98219"


class ChartDisplayError(DataValidationError):
    """A validated numeric value cannot be represented faithfully enough for a chart."""


@dataclass(frozen=True, slots=True)
class ChartBundle:
    """Three independent figures; price contains the price and shares subplots."""

    price: go.Figure
    macd: go.Figure
    rsi: go.Figure


def _number(value: Decimal | int, field: str) -> float:
    if isinstance(value, Decimal) and not value.is_finite():
        raise ChartDisplayError(f"{field} must be finite for display")
    try:
        result = float(value)
    except (OverflowError, ValueError) as exc:
        raise ChartDisplayError(f"{field} exceeds the finite chart display range") from exc
    if not isfinite(result):
        raise ChartDisplayError(f"{field} exceeds the finite chart display range")
    if value != 0 and result == 0:
        raise ChartDisplayError(f"{field} underflows to zero at the chart display boundary")
    return result


def _bars(view: AnalysisView, display_range: DateRange | None) -> tuple[OHLCVBar, ...]:
    if display_range is not None:
        if not isinstance(display_range, DateRange):
            raise DataValidationError("display_range must be DateRange or None")
        display_range = DateRange(display_range.start, display_range.end)
    return tuple(
        bar
        for bar in view.source.data.bars
        if display_range is None or display_range.start <= bar.trade_date <= display_range.end
    )


def _components(
    view: AnalysisView,
) -> list[tuple[str, IndicatorResult, IndicatorSeries]]:
    return [
        (f"{indicator.request.name.value}.{series.name}", indicator, series)
        for indicator in view.indicators
        for series in indicator.series
    ]


def detail_rows(view: AnalysisView, *, display_range: DateRange | None = None) -> list[DetailRow]:
    """Return original numeric text, with undefined indicators kept as None.

    Column names are ``indicator.component``; the view requires unique indicator names.
    Volume is shares, amount CNY and OHLC CNY/share. No float conversion occurs here.
    """
    checked = validate_view(view)
    components = [
        (key, dict(zip(indicator.dates, series.values, strict=True)))
        for key, indicator, series in _components(checked)
    ]
    rows: list[DetailRow] = []
    for bar in _bars(checked, display_range):
        row: DetailRow = {
            "date": bar.trade_date.isoformat(),
            "open": str(bar.open),
            "high": str(bar.high),
            "low": str(bar.low),
            "close": str(bar.close),
            "volume": str(bar.volume),
            "amount": None if bar.amount is None else str(bar.amount),
        }
        for key, values in components:
            value = values[bar.trade_date]
            row[key] = None if value is None else str(value)
        rows.append(row)
    return rows


def _style(figure: go.Figure, title: str, *, height: int) -> None:
    figure.update_layout(
        template="plotly_white",
        title={"text": title, "font": {"size": 17, "color": "#19343b"}},
        height=height,
        margin={"l": 65, "r": 25, "t": 65, "b": 40},
        paper_bgcolor="#ffffff",
        plot_bgcolor="#ffffff",
        font={"family": "sans-serif", "color": "#314b52", "size": 12},
        legend={"orientation": "h", "yanchor": "bottom", "y": 1.02, "x": 0},
        hovermode="x unified",
        hoverlabel={"bgcolor": "#ffffff"},
    )
    figure.update_xaxes(type="date", tickformat="%Y-%m-%d", gridcolor="#edf1f2")
    figure.update_yaxes(gridcolor="#edf1f2", zerolinecolor="#c7d5d8")


def build_daily_trend(history: DailyHistory, cutoff: date, display_count: int) -> go.Figure:
    """Plot observed closes and CNY turnover with a full-prefix MA before display cropping."""
    if type(display_count) is not int or display_count < 1:
        raise ChartDisplayError("显示观测数须为正整数。")
    prefix = tuple(row for row in history.rows if row.trade_date <= cutoff)
    averages = ma(tuple(row.close for row in prefix), WINDOW)
    visible = prefix[-display_count:]
    dates = [row.trade_date.isoformat() for row in visible]
    fig = make_subplots(rows=2, cols=1, shared_xaxes=True, row_heights=[0.7, 0.3])
    for name, values, color, panel in (
        ("收盘价", tuple(row.close for row in visible), "#344d67", 1),
        ("MA20", averages[-display_count:], _TEAL, 1),
        ("成交额", tuple(row.amount for row in visible), "#628aa3", 2),
    ):
        y = [None if value is None else _number(value, name) for value in values]
        original = [None if value is None else str(value) for value in values]
        unit = "元/股" if panel == 1 else "元"
        hover = name + " %{customdata} " + unit + "<extra></extra>"
        if panel == 1:
            trace = go.Scatter(
                name=name,
                x=dates,
                y=y,
                customdata=original,
                hovertemplate=hover,
                mode="lines+markers",
                marker_size=3,
                line_color=color,
                connectgaps=False,
            )
        else:
            trace = go.Bar(
                name=name,
                x=dates,
                y=y,
                customdata=original,
                hovertemplate=hover,
                marker_color=color,
            )
        fig.add_trace(trace, row=panel, col=1)
    _style(fig, f"{history.code} · 不复权收盘走势", height=480)
    fig.update_yaxes(title_text="元/股", row=1, col=1)
    fig.update_yaxes(title_text="成交额（元）", row=2, col=1)
    return fig


def _line(
    figure: go.Figure,
    dates: tuple[date, ...],
    indicator: IndicatorResult,
    series: IndicatorSeries,
    label: str,
    color: str,
    *,
    price: bool = False,
) -> None:
    values = dict(zip(indicator.dates, series.values, strict=True))
    selected = [values[day] for day in dates]
    trace = go.Scatter(
        x=[day.isoformat() for day in dates],
        y=[None if value is None else _number(value, label) for value in selected],
        customdata=[None if value is None else str(value) for value in selected],
        mode="lines",
        name=label,
        line={"color": color, "width": 1.8},
        connectgaps=False,
        hovertemplate="%{x}<br>" + label + ": %{customdata}<extra></extra>",
    )
    if price:
        figure.add_trace(trace, row=1, col=1)
    else:
        figure.add_trace(trace)


def _price(figure: go.Figure, bars: tuple[OHLCVBar, ...]) -> None:
    fields = ("open", "high", "low", "close")
    converted: dict[str, list[float]] = {field: [] for field in fields}
    for bar in bars:
        original = (bar.open, bar.high, bar.low, bar.close)
        numbers = tuple(
            _number(value, field) for field, value in zip(fields, original, strict=True)
        )
        for i, left in enumerate(original):
            for j, right in enumerate(original):
                if (left < right) != (numbers[i] < numbers[j]):
                    raise ChartDisplayError("float conversion loses OHLC geometry or direction")
        for field, number in zip(fields, numbers, strict=True):
            converted[field].append(number)
    days = [bar.trade_date.isoformat() for bar in bars]
    figure.add_trace(
        go.Candlestick(
            x=days,
            open=converted["open"],
            high=converted["high"],
            low=converted["low"],
            close=converted["close"],
            name="OHLC · CNY/share",
            increasing={"line": {"color": _UP}, "fillcolor": _UP},
            decreasing={"line": {"color": _DOWN}, "fillcolor": _DOWN},
            hovertext=[
                f"{bar.trade_date.isoformat()}<br>Open {bar.open}<br>High {bar.high}"
                f"<br>Low {bar.low}<br>Close {bar.close}<br>CNY/share"
                for bar in bars
            ],
            hoverinfo="text",
        ),
        row=1,
        col=1,
    )
    figure.add_trace(
        go.Bar(
            x=days,
            y=[_number(bar.volume, "volume") for bar in bars],
            customdata=[str(bar.volume) for bar in bars],
            name="Volume · shares",
            marker_color=[_UP if bar.close >= bar.open else _DOWN for bar in bars],
            hovertemplate="%{x}<br>Volume %{customdata} shares<extra></extra>",
        ),
        row=2,
        col=1,
    )


def build_charts(
    view: AnalysisView,
    *,
    display_range: DateRange | None = None,
    show_ma: bool = True,
    show_ema: bool = True,
    show_amount: bool = False,
) -> ChartBundle:
    """Validate full history, then plot selected dates without recalculating indicators."""
    checked = validate_view(view)
    if not all(type(control) is bool for control in (show_ma, show_ema, show_amount)):
        raise DataValidationError("overlay controls must be bool")
    bars = _bars(checked, display_range)
    dates = tuple(bar.trade_date for bar in bars)
    heights = [0.62, 0.19, 0.19] if show_amount else [0.76, 0.24]
    price = make_subplots(rows=len(heights), cols=1, shared_xaxes=True, row_heights=heights)
    macd = go.Figure()
    rsi = go.Figure()
    _price(price, bars)
    if show_amount:
        price.add_trace(
            go.Bar(
                x=[day.isoformat() for day in dates],
                y=[None if b.amount is None else _number(b.amount, "成交额") for b in bars],
                customdata=[None if b.amount is None else str(b.amount) for b in bars],
                name="成交额",
                marker_color="#628aa3",
                hovertemplate="%{x}<br>成交额 %{customdata} 元<extra></extra>",
            ),
            row=3,
            col=1,
        )
        price.update_yaxes(title_text="成交额（元）", row=3, col=1)
    for key, indicator, series in _components(checked):
        name = indicator.request.name
        if name is IndicatorName.MA and show_ma:
            _line(price, dates, indicator, series, key, _TEAL, price=True)
        elif name is IndicatorName.EMA and show_ema:
            _line(price, dates, indicator, series, key, _AMBER, price=True)
        elif name is IndicatorName.MACD:
            if series.name in ("dif", "signal"):
                _line(
                    macd, dates, indicator, series, key, _TEAL if series.name == "dif" else _AMBER
                )
            elif series.name == "histogram":
                lookup = dict(zip(indicator.dates, series.values, strict=True))
                values = [lookup[day] for day in dates]
                macd.add_trace(
                    go.Bar(
                        x=[day.isoformat() for day in dates],
                        y=[None if value is None else _number(value, key) for value in values],
                        customdata=[None if value is None else str(value) for value in values],
                        name=key,
                        marker_color=[
                            _UP if value is not None and value >= 0 else _DOWN for value in values
                        ],
                        hovertemplate="%{x}<br>" + key + ": %{customdata}<extra></extra>",
                    )
                )
        elif name is IndicatorName.RSI:
            _line(rsi, dates, indicator, series, key, _TEAL)
    if show_amount:
        _style(price, "不复权日线 · 价格、成交量与成交额", height=610)
    else:
        _style(price, "Price & volume · approximate chart values", height=540)
    _style(macd, "MACD · histogram = DIF − Signal", height=280)
    _style(rsi, "Wilder RSI · 30 / 70 reference levels", height=260)
    price.update_xaxes(rangeslider_visible=False)
    price.update_yaxes(title_text="CNY / share", row=1, col=1)
    price.update_yaxes(title_text="Shares", row=2, col=1)
    macd.update_yaxes(title_text="CNY / share")
    rsi.update_yaxes(title_text="RSI", range=[0, 100])
    for level in (30, 70):
        rsi.add_hline(y=level, line_dash="dot", line_color="#a2b4b8", line_width=1)
    return ChartBundle(price, macd, rsi)


def build_equity_chart(result: SingleStockResult) -> go.Figure:
    """Compare both close-marked portfolios on the same dates and starting capital."""
    figure = go.Figure()
    for name, portfolio, color in (
        ("策略", result.strategy, _TEAL),
        ("买入持有", result.benchmark, _AMBER),
    ):
        figure.add_trace(
            go.Scatter(
                x=[row.day.isoformat() for row in portfolio.daily],
                y=[_number(row.equity, "收盘净资产") for row in portfolio.daily],
                customdata=[str(row.equity) for row in portfolio.daily],
                mode="lines" if len(portfolio.daily) > 1 else "markers",
                name=name,
                line_color=color,
                hovertemplate=name + " %{customdata} 元<extra></extra>",
            )
        )
    _style(figure, "净值对比 · 同起始资金", height=360)
    figure.update_yaxes(title_text="账户净资产（元）")
    return figure


def build_rotation_charts(
    result: "RotationResult", benchmark_name: str
) -> tuple[go.Figure, go.Figure]:
    """Render normalized portfolio and benchmark NAV and their common-start excess."""
    days = [row.day.isoformat() for row in result.daily]
    initial = result.daily[0].equity
    try:
        with localcontext(indicator_context()):
            equity = [row.equity / initial for row in result.daily]
            benchmark = [row.benchmark_equity / initial for row in result.daily]
    except DecimalException as exc:
        raise ChartDisplayError("组合净值归一化超出 Decimal 显示范围") from exc

    nav = go.Figure()
    excess = go.Figure()
    for figure, label, values, color, hover in (
        (nav, "轮动策略", equity, _TEAL, str),
        (nav, benchmark_name, benchmark, _AMBER, str),
        (excess, "累计超额", result.relative.cumulative_excess, _TEAL, _percentage_text),
    ):
        figure.add_trace(
            go.Scatter(
                x=days,
                y=[_number(value, label) for value in values],
                customdata=[hover(value) for value in values],
                mode="lines" if len(days) > 1 else "markers",
                name=label,
                line_color=color,
                hovertemplate=label + " %{customdata}<extra></extra>",
            )
        )
    _style(nav, "策略与基准 · 归一化净值", height=355)
    nav.update_yaxes(title_text="收盘净值（起点 1）")
    _style(excess, "累计超额收益", height=290)
    excess.update_yaxes(title_text="策略减基准", tickformat=".1%")
    return nav, excess


def _percentage_text(value: Decimal) -> str:
    return format(value, "%")


def build_monthly_heatmap(performance: Performance) -> go.Figure:
    """Show observed monthly returns on a year-by-month grid with gaps left blank."""
    figure = go.Figure()
    returns = {(row.year, row.month): row.return_rate for row in performance.monthly_returns}
    years = sorted({year for year, _ in returns})
    months = range(1, 13)
    grid = [[returns.get((year, month)) for month in months] for year in years]
    values = [
        [None if rate is None else _number(rate, "月度收益率") for rate in row] for row in grid
    ]
    original = [[None if rate is None else format(rate, "%") for rate in row] for row in grid]
    bound = max((abs(rate) for row in values for rate in row if rate is not None), default=0.0)
    bound = bound or 1.0
    figure.add_trace(
        go.Heatmap(
            x=[f"{month}月" for month in months],
            y=[str(year) for year in years],
            z=values,
            customdata=original,
            colorscale=[[0, _DOWN], [0.5, "#f5f6f6"], [1, _UP]],
            zmin=-bound,
            zmax=bound,
            colorbar={"tickformat": ".1%"},
            hoverongaps=False,
            hovertemplate="%{y}年%{x}<br>收益率 %{customdata}<extra></extra>",
            xgap=2,
            ygap=2,
        )
    )
    _style(figure, "月度收益热力图", height=max(250, 130 + 36 * len(years)))
    figure.update_layout(hovermode="closest")
    figure.update_xaxes(type="category", showgrid=False)
    figure.update_yaxes(type="category", autorange="reversed", showgrid=False)
    return figure
