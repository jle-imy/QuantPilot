"""Hand-calculated scenarios using self-authored synthetic bars only."""

from dataclasses import replace
from datetime import date, timedelta
from decimal import ROUND_UP, Decimal, Inexact, localcontext

import pytest

from quantpilot.backtest.contracts import BacktestError, Side
from quantpilot.backtest.single_stock import (
    DailyEquity,
    OrderOutcome,
    OrderStatus,
    SingleStockConfig,
    StrategyKind,
    Trade,
    run_single_stock_backtest,
)
from quantpilot.data.contracts import OHLCVBar, StockSymbol

_DAY = date(2026, 3, 2)
_SYMBOL = StockSymbol.parse("600000.SH")
_FREE = SingleStockConfig(ma_window=2, fee_bps=Decimal(0), slippage_bps=Decimal(0))


def _bars(*quotes: tuple[str, str]) -> tuple[OHLCVBar, ...]:
    return tuple(
        OHLCVBar(
            _SYMBOL,
            _DAY + timedelta(days=2 * index),
            Decimal(opening),
            max(Decimal(opening), Decimal(close)),
            min(Decimal(opening), Decimal(close)),
            Decimal(close),
            1000,
        )
        for index, (opening, close) in enumerate(quotes)
    )


def test_hand_ledger_buy_sell_costs_and_same_cost_benchmark() -> None:
    bars = _bars(("10", "10"), ("10", "12"), ("11", "12"), ("9", "8"))
    config = SingleStockConfig(
        ma_window=2, initial_cash=Decimal(5000), fee_bps=Decimal(10), slippage_bps=Decimal(100)
    )
    result = run_single_stock_backtest(bars, config)
    d1, d2, d3, d4 = (bar.trade_date for bar in bars)
    strategy = result.strategy
    assert strategy.daily == (
        DailyEquity(d1, Decimal(10), Decimal(5000), 0, Decimal(0), Decimal(5000)),
        DailyEquity(d2, Decimal(12), Decimal(5000), 0, Decimal(0), Decimal(5000)),
        DailyEquity(d3, Decimal(12), Decimal("551.56"), 400, Decimal(4800), Decimal("5351.56")),
        DailyEquity(d4, Decimal(8), Decimal(4112), 0, Decimal(0), Decimal(4112)),
    )
    assert strategy.trades == (
        Trade(
            d2,
            d3,
            Side.BUY,
            400,
            Decimal(11),
            Decimal("11.11"),
            Decimal("4.44"),
            Decimal(44),
            Decimal("551.56"),
            400,
        ),
        Trade(
            d3,
            d4,
            Side.SELL,
            400,
            Decimal(9),
            Decimal("8.91"),
            Decimal("3.56"),
            Decimal(36),
            Decimal(4112),
            0,
        ),
    )
    assert strategy.orders == (
        OrderOutcome(d2, Side.BUY, 400, OrderStatus.FILLED, Decimal(12), d3, Decimal(11)),
        OrderOutcome(d3, Side.SELL, 400, OrderStatus.FILLED, Decimal(12), d4, Decimal(9)),
    )
    assert strategy.trade_count == 2
    assert strategy.total_fees == Decimal(8)
    assert strategy.total_slippage == Decimal(80)
    assert strategy.final_equity == Decimal(4112)
    assert strategy.total_return == Decimal("-0.1776")
    with localcontext() as ctx:
        ctx.prec = 34
        assert strategy.max_drawdown == Decimal("1239.56") / Decimal("5351.56")
        assert result.benchmark.max_drawdown == Decimal(1600) / Decimal("5755.96")
    benchmark = result.benchmark
    assert benchmark.trade_count == 1
    assert benchmark.trades == (
        Trade(
            d1,
            d2,
            Side.BUY,
            400,
            Decimal(10),
            Decimal("10.10"),
            Decimal("4.04"),
            Decimal(40),
            Decimal("955.96"),
            400,
        ),
    )
    assert tuple(row.equity for row in benchmark.daily) == tuple(
        map(Decimal, ("5000", "5755.96", "5755.96", "4155.96"))
    )
    assert benchmark.daily[-1].shares == 400
    assert benchmark.daily[-1].market_value == Decimal(3200)
    assert benchmark.total_fees == Decimal("4.04")
    assert benchmark.total_slippage == Decimal(40)
    assert benchmark.total_return == Decimal("-0.168808")


def test_open_gap_refuses_fixed_order_and_next_cheaper_open_cannot_upsize() -> None:
    bars = _bars(("10", "10"), ("12", "11"), ("5", "8"))
    config = replace(_FREE, initial_cash=Decimal(2000))
    result = run_single_stock_backtest(bars, config)
    d1, d2, d3 = (bar.trade_date for bar in bars)
    assert result.benchmark.orders == (
        OrderOutcome(
            d1, Side.BUY, 200, OrderStatus.INSUFFICIENT_AT_OPEN, Decimal(10), d2, Decimal(12)
        ),
        OrderOutcome(d2, Side.BUY, 100, OrderStatus.FILLED, Decimal(11), d3, Decimal(5)),
    )
    assert result.benchmark.trade_count == 1
    assert result.benchmark.total_fees == result.benchmark.total_slippage == 0
    assert result.benchmark.final_equity == Decimal(2300)
    assert result.strategy.orders == (
        OrderOutcome(d2, Side.BUY, 100, OrderStatus.FILLED, Decimal(11), d3, Decimal(5)),
        OrderOutcome(d3, Side.SELL, 100, OrderStatus.PENDING, Decimal(8)),
    )
    assert result.strategy.trades[0].shares == 100
    assert result.strategy.daily[-1].cash == Decimal(1500)
    assert result.strategy.final_equity == Decimal(2300)


def test_fee_is_included_even_when_cash_exactly_covers_open_notional() -> None:
    bars = _bars(("9", "9"), ("10", "10"), ("10", "10"))
    result = run_single_stock_backtest(
        bars, replace(_FREE, initial_cash=Decimal(1000), fee_bps=Decimal(10))
    )
    assert result.benchmark.orders[0].status is OrderStatus.INSUFFICIENT_AT_OPEN
    assert result.strategy.orders[0].status is OrderStatus.INSUFFICIENT_AT_SIGNAL
    assert result.strategy.orders[0].shares == 0
    assert result.strategy.orders[0].attempt_day is None
    for portfolio in (result.strategy, result.benchmark):
        assert portfolio.trades == ()
        assert portfolio.total_fees == portfolio.total_slippage == portfolio.max_drawdown == 0
        assert portfolio.total_return == 0


def test_maximum_lots_use_one_rounded_fee_for_the_whole_order() -> None:
    bars = _bars(("1", "1"), ("1", "1"))
    config = replace(_FREE, initial_cash=Decimal("200.01"), fee_bps=Decimal("0.6"))
    trade = run_single_stock_backtest(bars, config).benchmark.trades[0]
    assert trade.shares == 200
    assert trade.fees == Decimal("0.01")
    assert trade.cash_after == Decimal(0)


def test_next_observed_open_does_not_use_full_day_volume_for_capacity() -> None:
    bars = _bars(("10", "10"), ("10", "12"), ("11", "11"))
    zero_volume = (bars[0], replace(bars[1], volume=0), replace(bars[2], volume=0))
    result = run_single_stock_backtest(bars, _FREE)
    assert result == run_single_stock_backtest(zero_volume, _FREE)
    assert result.benchmark.trades[0].fill_day == _DAY + timedelta(days=2)
    assert result.strategy.trades[0].fill_day == _DAY + timedelta(days=4)


def test_dual_ma_needs_a_cross_and_preserves_history_when_future_bars_are_appended() -> None:
    bars = _bars(("10", "10"), ("9", "9"), ("12", "12"), ("12", "12"), ("8", "8"), ("9", "9"))
    config = replace(_FREE, strategy=StrategyKind.MA_CROSS, fast_window=1, slow_window=2)
    result = run_single_stock_backtest(bars, config)
    assert [(t.signal_day, t.fill_day, t.side, t.shares) for t in result.strategy.trades] == [
        (bars[2].trade_date, bars[3].trade_date, Side.BUY, 8300),
        (bars[4].trade_date, bars[5].trade_date, Side.SELL, 8300),
    ]
    assert result.strategy.final_equity == Decimal(75100)
    for count in range(1, len(bars)):
        prefix = run_single_stock_backtest(bars[:count], config)
        cutoff = bars[count - 1].trade_date
        for short, full in (
            (prefix.strategy, result.strategy),
            (prefix.benchmark, result.benchmark),
        ):
            assert short.daily == full.daily[:count]
            assert short.trades == tuple(trade for trade in full.trades if trade.fill_day <= cutoff)
            if short.orders and short.orders[-1].status is OrderStatus.PENDING:
                pending = short.orders[-1]
                resolved = full.orders[len(short.orders) - 1]
                assert pending.signal_day == resolved.signal_day
                assert pending.shares == resolved.shares


def test_dual_ma_does_not_treat_first_defined_positive_comparison_as_a_cross() -> None:
    bars = _bars(("10", "10"), ("11", "11"), ("12", "12"))
    config = replace(_FREE, strategy=StrategyKind.MA_CROSS, fast_window=1, slow_window=2)
    assert run_single_stock_backtest(bars, config).strategy.orders == ()


def test_single_day_keeps_first_close_benchmark_order_pending_and_all_cash() -> None:
    bars = _bars(("10", "10"))
    result = run_single_stock_backtest(bars, _FREE)
    assert result.strategy.orders == ()
    assert result.benchmark.orders == (
        OrderOutcome(_DAY, Side.BUY, 10000, OrderStatus.PENDING, Decimal(10)),
    )
    assert result.strategy.daily == result.benchmark.daily
    assert result.benchmark.trade_count == 0


def test_tick_and_metrics_are_independent_of_ambient_decimal_context() -> None:
    bars = _bars(("10", "10"), ("10.00011", "10.25"), ("10", "10"))
    config = replace(_FREE, initial_cash=Decimal(2500))
    expected = run_single_stock_backtest(bars, config)
    assert expected.benchmark.trades[0].fill_price == Decimal("10.0002")
    assert expected.benchmark.trades[0].slippage == Decimal("0.02")
    with localcontext() as ctx:
        ctx.prec = 3
        ctx.rounding = ROUND_UP
        ctx.clear_flags()
        ctx.flags[Inexact] = True
        flags_before = ctx.flags.copy()
        assert run_single_stock_backtest(bars, config) == expected
        assert ctx.prec == 3 and ctx.rounding == ROUND_UP
        assert ctx.flags.copy() == flags_before


@pytest.mark.parametrize(
    "overrides",
    [
        {"ma_window": True},
        {"ma_window": 0},
        {"fast_window": 20},
        {"initial_cash": Decimal(0)},
        {"initial_cash": Decimal("0.011")},
        {"fee_bps": Decimal("NaN")},
        {"fee_bps": Decimal(1001)},
        {"slippage_bps": Decimal(-1)},
    ],
)
def test_config_rejects_invalid_inputs(overrides: dict[str, object]) -> None:
    with pytest.raises(BacktestError):
        SingleStockConfig(**overrides)  # type: ignore[arg-type]


def test_bars_must_be_nonempty_unique_sorted_and_for_one_stock() -> None:
    first, second = _bars(("10", "10"), ("11", "11"))
    other = replace(second, symbol=StockSymbol.parse("000001.SZ"))
    for bad_bars in ((), (second, first), (first, first), (first, other)):
        with pytest.raises(BacktestError):
            run_single_stock_backtest(bad_bars, _FREE)


def test_unrepresentable_nonzero_cost_fails_explicitly() -> None:
    config = replace(_FREE, fee_bps=Decimal("1e-99999999"))
    with pytest.raises(BacktestError, match="Decimal calculation policy"):
        run_single_stock_backtest(_bars(("10", "10")), config)
