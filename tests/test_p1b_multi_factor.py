"""Hand-worked, offline cross sections on each stock's observed history."""

from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal as D

from quantpilot.backtest.ashare import SignalMode
from quantpilot.data.contracts import OHLCVBar, StockSymbol
from quantpilot.screener.multi_factor import (
    Channel,
    MultiFactorRule,
    Ranking,
    SelectionStatus,
    select_cross_section,
)
from quantpilot.screener.service import DailyHistory, ScreenDay


def _history(code, prices, factors=None):
    rows = []
    for i, price in enumerate(prices):
        day = date(2024, 1, 2) + timedelta(days=i)
        p = D(price)
        bar = OHLCVBar(StockSymbol.parse(code), day, p, p, p, p, 100, p * 100)
        rows.append(ScreenDay(day, p, bar.amount, bar, D(factors[i]) if factors else None))
    return DailyHistory(code, tuple(rows))


def test_tie_break_halt_and_future_append_do_not_change_ranking():
    a = _history("600001.SH", (10, 10, 12))
    b = _history("000001.SZ", (20, 20, 24))
    suspended = _history("300001.SZ", (10, 30))
    rule = MultiFactorRule(top_k=1, ma_window=2, roc_period=2, atr_period=1)
    day = a.rows[-1].trade_date
    snap = select_cross_section((a, b, suspended), day, rule)
    assert snap.targets == (b.code,)
    by_code = {r.symbol: r for r in snap.candidates}
    assert by_code[a.code].rank == 2 and by_code[a.code].status is SelectionStatus.OUTSIDE_TOP_K
    assert by_code[b.code].score == D("0.2")
    assert by_code[suspended.code].status is SelectionStatus.SUSPENDED_OR_NO_BAR
    future = _history(a.code, (10, 10, 12, 90))
    assert snap == select_cross_section((b, suspended, future), day, rule)


def test_qfq_anchors_all_ohlc_and_only_required_filters_consume_warmup():
    history = _history("600001.SH", (10, 12, 7), (1, 1, 2))
    day = history.rows[-1].trade_date
    rule = MultiFactorRule(
        roc_period=1,
        ma_window=2,
        donchian_window=2,
        atr_period=1,
        channel=Channel.DONCHIAN,
        signal_mode=SignalMode.DYNAMIC_QFQ,
    )
    (row,) = select_cross_section((history,), day, rule).candidates
    assert row.status is SelectionStatus.SELECTED
    assert row.readings.average == D("6.5") and row.readings.donchian_upper == 6
    assert row.readings.atr == 1 and row.readings.rsi is None
    assert select_cross_section(
        (_history(history.code, (10, 12, 7, 4), (1, 1, 2, 4)),), day, rule
    ).candidates == (row,)
    assert not select_cross_section(
        (history,), day, replace(rule, signal_mode=SignalMode.RAW)
    ).targets
    assert not select_cross_section((history,), day, replace(rule, max_rsi=D(100))).targets


def test_liquidity_risk_and_channel_filters_with_independent_expected_readings():
    h = _history("600001.SH", (8, 9, 10))
    day = h.rows[-1].trade_date
    rule = MultiFactorRule(
        ma_window=2,
        roc_period=1,
        amount_window=2,
        atr_period=1,
        max_atr_pct=D(".1"),
        rsi_period=2,
        max_rsi=D(100),
        ranking=Ranking.LOW_VOLATILITY,
        min_median_amount_cny=D(950),
        bollinger_window=2,
        channel=Channel.BOLLINGER_MIDDLE,
    )
    (row,) = select_cross_section((h,), day, rule).candidates
    assert row.score == D(".1") and row.status is SelectionStatus.SELECTED
    assert row.readings.median_amount == 950 and row.readings.bollinger_upper == D("10.5")
    tighter = replace(
        rule, max_rsi=D(99), channel=Channel.BOLLINGER_UPPER, min_median_amount_cny=D(951)
    )
    (failed,) = select_cross_section((h,), day, tighter).candidates
    assert len(failed.reasons) == 3 and failed.status is SelectionStatus.FILTERED
    last = h.rows[-1]
    missing = replace(
        h, rows=(*h.rows[:-1], replace(last, amount=None, bar=replace(last.bar, amount=None)))
    )
    assert select_cross_section((missing,), day, rule).candidates[0].reasons == ("窗口内缺成交额",)
