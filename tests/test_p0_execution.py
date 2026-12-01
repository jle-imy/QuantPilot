"""Offline hand-ledger checks for sizing, opening restrictions and ex-date timing."""

from dataclasses import replace
from datetime import date, timedelta
from decimal import ROUND_DOWN, Decimal, localcontext

import pytest

from quantpilot.backtest.contracts import BacktestError, Side
from quantpilot.backtest.single_stock import (
    CorporateAction,
    CostMode,
    OrderStatus,
    SignalMode,
    SingleStockConfig,
    StrategyKind,
    _signal_ma,
    _strategy_signals,
    price_limits,
    run_single_stock_backtest,
)
from quantpilot.data.contracts import OHLCVBar, StockSymbol
from quantpilot.indicators.precision import indicator_context

D = Decimal
_FREE = SingleStockConfig(ma_window=2, fee_bps=D(0), slippage_bps=D(0))
_STANDARD = replace(_FREE, cost_mode=CostMode.A_SHARE_STANDARD)


def _bars(*prices: tuple[str, str], code: str = "600000.SH") -> tuple[OHLCVBar, ...]:
    result = []
    for i, (opening, closing) in enumerate(prices):
        op, cl = D(opening), D(closing)
        result.append(
            OHLCVBar(
                StockSymbol.parse(code),
                date(2024, 1, 1) + timedelta(days=2 * i),
                op,
                max(op, cl),
                min(op, cl),
                cl,
                2000,
            )
        )
    return tuple(result)


def test_standard_roundtrip_fees_and_t_plus_one() -> None:
    bars = _bars(("9", "9"), ("9", "10"), ("10", "9"), ("9", "9"))
    config = replace(_STANDARD, initial_cash=D("1005.01"))
    result = run_single_stock_backtest(bars, config).strategy
    buy, sell = result.trades
    assert buy.signal_day == bars[1].trade_date and buy.fill_day == bars[2].trade_date
    assert sell.signal_day == buy.fill_day and sell.fill_day == bars[3].trade_date
    assert (buy.shares, buy.commission, buy.transfer_fee, buy.stamp_duty, buy.fees) == (
        100,
        5,
        D(".01"),
        0,
        D("5.01"),
    )
    assert (sell.shares, sell.commission, sell.transfer_fee, sell.stamp_duty, sell.fees) == (
        100,
        5,
        D(".01"),
        D(".45"),
        D("5.46"),
    )
    assert buy.cash_after == 0 and sell.cash_after == D("894.54")
    assert result.total_fees == D("10.47") and result.performance.win_rate == 0
    short = run_single_stock_backtest(bars, replace(config, initial_cash=D("1005.00"))).strategy
    assert short.orders[0].status is OrderStatus.INSUFFICIENT_AT_SIGNAL


@pytest.mark.parametrize(
    ("code", "transfer", "fee"),
    [
        ("601398.SH", None, ".16"),
        ("000001.SZ", None, ".15"),
        ("920001.BJ", None, ".15"),
        ("920001.BJ", D("2.0"), ".35"),
        ("600000.SH", D("0"), ".15"),
    ],
)
def test_fee_waiver_and_market_overrides(code, transfer, fee):
    bars = _bars(("10", "10"), ("10", "10"), code=code)
    config = replace(
        _STANDARD, initial_cash=D("1005"), minimum_commission=D(0), transfer_fee_bps=transfer
    )
    (trade,) = run_single_stock_backtest(bars, config).benchmark.trades
    assert trade.shares == 100 and trade.commission == D(".15")
    assert trade.fees == D(fee) and trade.slippage == trade.stamp_duty == 0


def test_maximum_whole_order_checks_next_lot_with_minimum_and_transfer_fee() -> None:
    bars = _bars((".0001", ".0001"), (".0001", ".0001"))
    # At the cap the gross is 100000, commission floor 5, transfer fee 10.
    config = replace(
        _STANDARD, commission_bps=D(0), transfer_fee_bps=D(1), initial_cash=D("100015.00")
    )
    cap = run_single_stock_backtest(bars, config).benchmark.trades[0]
    assert cap.shares == 10**9 and cap.cash_after == 0
    with pytest.raises(BacktestError, match="supported share quantity"):
        run_single_stock_backtest(bars, replace(config, initial_cash=D("100015.01")))


def test_two_lots_pay_one_minimum_and_one_rounded_transfer() -> None:
    bars = _bars(("10", "10"), ("10", "10"))
    config = replace(_STANDARD, initial_cash=D("2005.02"))
    (trade,) = run_single_stock_backtest(bars, config).benchmark.trades
    assert (trade.shares, trade.commission, trade.transfer_fee, trade.cash_after) == (
        200,
        5,
        D(".02"),
        0,
    )
    below = run_single_stock_backtest(bars, replace(config, initial_cash=D("2005.01")))
    assert below.benchmark.trades[0].shares == 100


def test_each_dynamic_mean_uses_the_factor_at_its_own_close() -> None:
    closes = tuple(map(D, ("10", "12", "7", "4")))
    factors = tuple(map(D, ("1", "1", "2", "4")))
    # The first complete window retains its original 11, even after two later ex-dates.
    with localcontext(indicator_context()):
        assert _signal_ma(closes, 2, factors) == (None, D(11), D("6.5"), D("3.75"))


@pytest.mark.parametrize(
    ("code", "low", "high"),
    [
        ("600000.SH", "9.05", "11.06"),
        ("001000.SZ", "9.05", "11.06"),
        ("688001.SH", "8.04", "12.06"),
        ("300001.SZ", "8.04", "12.06"),
        ("301001.SZ", "8.04", "12.06"),
        ("920001.BJ", "7.04", "13.07"),
    ],
)
def test_board_limits_use_exchange_half_up_in_local_context(code, low, high):
    with localcontext(prec=2, rounding=ROUND_DOWN) as ctx:
        assert price_limits(StockSymbol.parse(code), D("10.05")) == (D(low), D(high))
        assert ctx.prec == 2 and ctx.rounding == ROUND_DOWN


@pytest.mark.parametrize("one_price", [False, True])
def test_rejected_limits_expire_at_open_and_position_follows_subsequent_signals(one_price):
    bars = _bars(("9", "9"), ("9", "10"), ("11", "11"), ("11", "10"), ("9", "9"), ("9", "9"))
    if not one_price:
        bars = tuple(replace(b, high=b.high + D(".1"), low=b.low - D(".1")) for b in bars)
    config = replace(_FREE, enforce_price_limits=True)
    book = run_single_stock_backtest(bars, config).strategy
    assert [o.status for o in book.orders] == [
        OrderStatus.LIMIT_UP_BLOCKED,
        OrderStatus.FILLED,
        OrderStatus.LIMIT_DOWN_BLOCKED,
        OrderStatus.FILLED,
    ]
    buy, sell = book.trades
    assert buy.fill_day == bars[3].trade_date and sell.fill_day == bars[5].trade_date
    assert book.daily[2].shares == book.daily[5].shares == 0
    assert book.daily[3].shares == book.daily[4].shares == buy.shares
    assert book.daily[3].cash == book.daily[4].cash
    assert book.orders[0].attempt_day == bars[2].trade_date
    assert book.orders[2].attempt_day == bars[4].trade_date


def test_limit_only_blocks_its_own_side_and_opening_cash_still_applies():
    config = replace(_FREE, enforce_price_limits=True, initial_cash=D(1400))
    prices = _bars(("9", "9"), ("9", "10"), ("9", "9"), ("10", "10"))
    buys, sells = run_single_stock_backtest(prices, config).strategy.trades
    assert buys.open_price == 9 and sells.open_price == 10
    gap = _bars(("10", "10"), ("10.5", "10.5"))
    book = run_single_stock_backtest(gap, replace(config, initial_cash=D(1000))).benchmark
    assert book.orders[0].status is OrderStatus.INSUFFICIENT_AT_OPEN


@pytest.mark.parametrize("strategy", list(StrategyKind))
def test_dynamic_signals_orders_fills_and_ledger_are_prefix_invariant(strategy):
    bars = _bars(
        ("10", "10"),
        ("9", "9"),
        ("10", "10"),
        ("10", "11"),
        ("11", "12"),
        ("6", "6.5"),
        ("6.5", "6"),
        ("5.5", "5.5"),
        ("2.75", "3"),
    )
    factors = tuple(map(D, ("1", "1", "1", "1", "1", "2", "2", "2", "4")))
    actions = (
        CorporateAction(bars[5].trade_date, D(2), D(0)),
        CorporateAction(bars[8].trade_date, D(2), D(0)),
    )
    config = replace(
        _FREE, strategy=strategy, signal_mode=SignalMode.DYNAMIC_QFQ, fast_window=1, slow_window=2
    )
    full = run_single_stock_backtest(bars, config, adj_factors=factors, corporate_actions=actions)
    closes = tuple(b.close for b in bars)
    with localcontext(indicator_context()):
        signals = _strategy_signals(closes, config, factors)
        # On the first split the prior close expressed on today's scale is 6.
        assert signals[5] is (Side.BUY if strategy is StrategyKind.ABOVE_MA else None)
        assert signals[6] is Side.SELL
        for n in range(1, len(bars)):
            cutoff = bars[n - 1].trade_date
            short = run_single_stock_backtest(
                bars[:n],
                config,
                adj_factors=factors[:n],
                corporate_actions=tuple(a for a in actions if a.ex_date <= cutoff),
            )
            assert signals[:n] == _strategy_signals(closes[:n], config, factors[:n])
            for prefix, entire in (
                (short.strategy, full.strategy),
                (short.benchmark, full.benchmark),
            ):
                assert entire.daily[:n] == prefix.daily
                assert prefix.trades == tuple(t for t in entire.trades if t.fill_day <= cutoff)
                expected = tuple(
                    replace(o, status=OrderStatus.PENDING, attempt_day=None, open_price=None)
                    if o.attempt_day and o.attempt_day > cutoff
                    else o
                    for o in entire.orders
                    if o.signal_day <= cutoff
                )
                assert prefix.orders == expected


def test_split_credits_overnight_holder_before_pending_sale_and_realizes_dividend() -> None:
    bars = _bars(("9", "9"), ("9", "10"), ("10", "9"), ("4.6", "4.6"))
    action = CorporateAction(bars[3].trade_date, D(2), D(".81505"))
    result = run_single_stock_backtest(
        bars, replace(_FREE, initial_cash=D(1000)), corporate_actions=(action,)
    )
    book = result.strategy
    assert book.orders[-1].shares == 100 and book.trades[-1].shares == 200
    assert book.action_postings[0].cash_dividend == D("81.50")  # 81.505, half even
    assert book.final_equity == D("1001.50") and book.performance.win_rate == 1
    assert book.settled_sell_pnls == (D("1.50"),)
    # A pending buy executed on ex-date has no overnight entitlement.
    action = replace(action, ex_date=bars[2].trade_date)
    new_buy = run_single_stock_backtest(bars, _FREE, corporate_actions=(action,)).strategy
    assert new_buy.action_postings[0].shares_after == new_buy.action_postings[0].cash_dividend == 0


def test_fractional_explicit_split_and_missing_entitlements() -> None:
    bars = _bars(("10", "10"), ("10", "10"), ("8", "8"))
    config = replace(_FREE, initial_cash=D(1000), signal_mode=SignalMode.DYNAMIC_QFQ)
    factors = (D(1), D(1), D("1.25"))
    action = CorporateAction(bars[2].trade_date, D("1.25"), D(0))
    posted = run_single_stock_backtest(
        bars, config, adj_factors=factors, corporate_actions=(action,)
    )
    assert posted.benchmark.daily[-1].shares == 125 and posted.benchmark.final_equity == 1000
    factor_only = run_single_stock_backtest(bars, config, adj_factors=factors)
    assert (
        factor_only.benchmark.daily[-1].shares == 100 and factor_only.benchmark.final_equity == 800
    )
    with pytest.raises(BacktestError, match="whole-share"):
        run_single_stock_backtest(
            bars,
            config,
            adj_factors=factors,
            corporate_actions=(replace(action, split_ratio=D("1.001")),),
        )
    for invalid in ((action, action), (replace(action, ex_date=date(2020, 1, 1)),)):
        with pytest.raises(BacktestError, match="unique observed"):
            run_single_stock_backtest(bars, _FREE, corporate_actions=invalid)


@pytest.mark.parametrize(
    "factors", [None, (D(1),), (D(0), D(1)), (D("NaN"), D(1)), (D(1), D("Infinity"))]
)
def test_dynamic_signals_require_a_complete_finite_factor_series(factors):
    with pytest.raises(BacktestError, match="adj_factors"):
        run_single_stock_backtest(
            _bars(("10", "10"), ("10", "10")),
            replace(_FREE, signal_mode=SignalMode.DYNAMIC_QFQ),
            adj_factors=factors,
        )
