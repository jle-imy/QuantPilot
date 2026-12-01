"""Hand-calculated synthetic ex-date limits and multi-stock observation alignment."""

from datetime import date, timedelta
from decimal import Decimal, Inexact, localcontext
from itertools import pairwise

import pytest

from quantpilot.backtest.ashare import CorporateAction
from quantpilot.backtest.contracts import BacktestError, Side
from quantpilot.backtest.single_stock import (
    OrderStatus,
    SingleStockConfig,
    run_single_stock_backtest,
)
from quantpilot.data.contracts import OHLCVBar, StockSymbol
from quantpilot.indicators import donchian_channel
from quantpilot.screener.synthetic_universe import synthetic_universe


def _bar(i: int, opening: str, closing: str) -> OHLCVBar:
    op, cl = Decimal(opening), Decimal(closing)
    return OHLCVBar(
        StockSymbol.parse("600000.SH"),
        date(2024, 1, 2) + timedelta(days=i),
        op,
        max(op, cl),
        min(op, cl),
        cl,
        10000,
    )


_LIMITS = SingleStockConfig(ma_window=2, enforce_price_limits=True, slippage_bps=Decimal(0))


@pytest.mark.parametrize(
    ("opening", "expected"),
    [
        ("5.00", OrderStatus.FILLED),
        ("4.51", OrderStatus.FILLED),
        ("4.50", OrderStatus.LIMIT_DOWN_BLOCKED),
    ],
)
def test_ex_date_sale_uses_adjusted_reference(opening, expected):
    bars = (
        _bar(0, "10", "10"),
        _bar(1, "10", "10.40"),
        _bar(2, "10.4", "10.20"),
        _bar(3, opening, opening),
    )
    event = CorporateAction(bars[-1].trade_date, Decimal(2), Decimal(".20"))
    book = run_single_stock_backtest(bars, _LIMITS, corporate_actions=(event,)).strategy
    sell = next(order for order in book.orders if order.side is Side.SELL)
    assert sell.status is expected and sell.attempt_day == event.ex_date
    adjusted_shares = book.daily[-2].shares * 2
    assert book.action_postings[0].shares_after == adjusted_shares
    assert book.daily[-1].shares == (0 if expected is OrderStatus.FILLED else adjusted_shares)


def test_adjusted_upper_limit_blocks_buy_and_tiny_ex_reference_fails_even_without_order():
    bars = (_bar(0, "10.20", "10.20"), _bar(1, "5.50", "5.50"))
    event = CorporateAction(bars[1].trade_date, Decimal(2), Decimal(".20"))
    assert (
        run_single_stock_backtest(bars, _LIMITS, corporate_actions=(event,))
        .benchmark.orders[0]
        .status
        is OrderStatus.LIMIT_UP_BLOCKED
    )
    three = (*bars, _bar(2, "2", "2"))
    bad = CorporateAction(three[-1].trade_date, Decimal(2), Decimal("5.4999"))
    with pytest.raises(BacktestError, match="除权参考价低于"):
        run_single_stock_backtest(three, _LIMITS, corporate_actions=(bad,))


def test_universe_has_distinct_paths_aligned_benchmark_gaps_limits_and_explicit_events():
    pool = synthetic_universe()
    with localcontext(prec=3) as ctx:
        ctx.traps[Inexact] = True
        before = ctx.flags.copy()
        assert pool == synthetic_universe() and ctx.flags.copy() == before
    assert pool.is_synthetic and all(m.is_synthetic for m in pool.members)
    codes = {m.history.code for m in pool.members}
    assert len(pool.members) == len(codes) == 20 and {c[:3] for c in codes} == {
        "600",
        "000",
        "300",
        "688",
    }
    assert pool.benchmark.is_synthetic
    axis = [p.day for p in pool.benchmark.points]
    assert len(axis) == 200 and axis == sorted(set(axis))
    assert pool.benchmark.points[0].close == 1000 and all(
        p.close > 0 for p in pool.benchmark.points
    )
    event_count = 0
    limit_days = set()
    for member in pool.members:
        rows = member.history.rows
        dates = [r.trade_date for r in rows]
        assert len(rows) >= 180 and dates == sorted(set(dates)) and set(dates) <= set(axis)
        closes = [r.close for r in rows]
        if "停牌" in member.style:
            assert len(set(axis) - set(dates)) == 7
            after_gap = dates.index(axis[62])
            bars = tuple(r.bar for r in rows)
            assert donchian_channel(bars, 3)[0][after_gap] == max(
                b.high for b in bars[after_gap - 3 : after_gap]
            )
        if "阴跌" in member.style:
            assert all(b < a for a, b in pairwise(closes))
        if "领涨" in member.style and not member.corporate_actions:
            assert closes[-1] > closes[0] * Decimal("1.4")
        if "区间" in member.style and not member.corporate_actions:
            assert max(closes) - min(closes) < 1
        for prior, current in pairwise(rows):
            b = current.bar
            if b.open == b.high == b.low == b.close:
                limit_days.add(b.close / prior.close > 1)
        for action in member.corporate_actions:
            i = dates.index(action.ex_date)
            prior, current = rows[i - 1 : i + 1]
            ref = (prior.close - action.cash_dividend_per_share) / action.split_ratio
            assert abs(current.bar.open - ref) <= Decimal(".005")
            assert abs(prior.close * prior.adj_factor / current.adj_factor - ref) < Decimal("1e-24")
            assert current.adj_factor > prior.adj_factor and action.split_ratio == 2
            event_count += 1
    assert event_count >= 2 and limit_days == {True, False}
