"""Hand-worked P0 performance and monthly heatmap cases."""

from datetime import date
from decimal import Decimal, Inexact, localcontext

import pytest

from quantpilot.backtest.contracts import BacktestError
from quantpilot.backtest.performance import MonthlyReturn, calculate_performance
from quantpilot.backtest.single_stock import DailyEquity
from quantpilot.ui.charts import build_monthly_heatmap


def _equity(day: str, amount: str) -> DailyEquity:
    cash = Decimal(amount)
    return DailyEquity(date.fromisoformat(day), Decimal(1), cash, 0, Decimal(0), cash)


def test_annualized_metrics_and_realized_sell_statistics_match_hand_calculation() -> None:
    daily = (
        _equity("2024-01-02", "100"),
        _equity("2024-01-03", "110"),
        _equity("2024-01-05", "99"),
    )
    pnls = (Decimal(30), Decimal(10), Decimal(-10), Decimal(0))
    with localcontext(prec=4) as context:
        context.traps[Inexact] = True
        flags_before = context.flags.copy()
        performance = calculate_performance(
            daily, Decimal(100), Decimal(".1"), pnls, Decimal(".02")
        )
        assert context.flags.copy() == flags_before

    # Daily returns are +10% and -10%. Their sample variance is 0.02.
    # Over 126 repetitions, the paired gross return is (110/100 * 99/110)^126.
    with localcontext(prec=50):
        expected_annualized = Decimal(".99") ** 126 - 1
        expected_volatility = Decimal("5.04").sqrt()
        expected_sharpe = -Decimal(".02") / expected_volatility
        expected_calmar = expected_annualized * 10
    for actual, expected in (
        (performance.annualized_return, expected_annualized),
        (performance.annualized_volatility, expected_volatility),
        (performance.sharpe_ratio, expected_sharpe),
        (performance.calmar_ratio, expected_calmar),
    ):
        assert actual is not None
        assert abs(actual - expected) < Decimal("1e-30")
    assert performance.win_rate == Decimal(".5")
    assert performance.profit_loss_ratio == Decimal(2)


@pytest.mark.parametrize("periods", [0, 1])
def test_annualized_metrics_require_two_daily_periods(periods: int) -> None:
    daily = (_equity("2024-01-02", "100"), _equity("2024-01-03", "102"))[: periods + 1]
    performance = calculate_performance(daily, Decimal(100), Decimal(0), (), Decimal(0))
    assert performance.annualized_return is None
    assert performance.annualized_volatility is None
    assert performance.sharpe_ratio is None
    assert performance.calmar_ratio is None
    assert performance.win_rate is None
    assert performance.profit_loss_ratio is None


def test_flat_equity_and_breakeven_sell_preserve_zero_values() -> None:
    daily = tuple(_equity(f"2024-01-0{day}", "100") for day in (2, 3, 4))
    performance = calculate_performance(daily, Decimal(100), Decimal(0), (Decimal(0),), Decimal(0))
    assert performance.annualized_return == Decimal(0)
    assert performance.annualized_volatility == Decimal(0)
    assert performance.sharpe_ratio is None
    assert performance.calmar_ratio is None
    assert performance.win_rate == Decimal(0)
    assert performance.profit_loss_ratio is None


def test_complete_loss_keeps_compound_return_and_leaves_zero_base_returns_undefined() -> None:
    daily = (
        _equity("2024-01-02", "100"),
        _equity("2024-01-03", "50"),
        _equity("2024-02-05", "0"),
        _equity("2024-03-05", "0"),
    )
    performance = calculate_performance(daily, Decimal(100), Decimal(1), (), Decimal(0))
    assert performance.annualized_return == Decimal(-1)
    assert performance.calmar_ratio == Decimal(-1)
    assert performance.annualized_volatility is None
    assert performance.sharpe_ratio is None
    assert performance.monthly_returns == (
        MonthlyReturn(2024, 1, Decimal("-.5")),
        MonthlyReturn(2024, 2, Decimal(-1)),
        MonthlyReturn(2024, 3, None),
    )


def test_month_end_returns_and_heatmap_keep_months_without_observations_blank() -> None:
    daily = (
        _equity("2024-11-01", "102"),
        _equity("2024-11-25", "110"),
        _equity("2025-01-05", "110"),
        _equity("2025-03-05", "99"),
    )
    performance = calculate_performance(daily, Decimal(100), Decimal(".1"), (), Decimal(0))
    assert performance.monthly_returns == (
        MonthlyReturn(2024, 11, Decimal(".1")),
        MonthlyReturn(2025, 1, Decimal(0)),
        MonthlyReturn(2025, 3, Decimal("-.1")),
    )
    trace = build_monthly_heatmap(performance).data[0]
    assert trace.x == tuple(f"{month}月" for month in range(1, 13))
    assert trace.y == ("2024", "2025")
    assert list(trace.z[0][10:]) == [0.1, None]
    assert list(trace.z[1][:3]) == [0.0, None, -0.1]
    assert trace.customdata[1][2] == "-10%"
    assert (trace.zmin, trace.zmax) == (-0.1, 0.1)
    assert trace.hoverongaps is False


def test_performance_rejects_duplicate_dates_and_nonfinite_sell_pnl() -> None:
    initial_cash = Decimal(100)
    row = _equity("2024-01-02", "100")
    with pytest.raises(BacktestError, match="strictly increasing"):
        calculate_performance((row, row), initial_cash, Decimal(0), (), Decimal(0))
    with pytest.raises(BacktestError, match="realized_pnls"):
        calculate_performance((row,), initial_cash, Decimal(0), (Decimal("NaN"),), Decimal(0))
