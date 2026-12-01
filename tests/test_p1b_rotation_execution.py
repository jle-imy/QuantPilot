"""Independent offline ledgers for multi-stock rotation and benchmark replay."""

from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal as D
from decimal import localcontext

import pytest

from quantpilot.backtest.ashare import CorporateAction, CostMode, SignalMode
from quantpilot.backtest.contracts import BacktestError, Side
from quantpilot.backtest.rotation import run_rotation
from quantpilot.backtest.single_stock import SingleStockConfig
from quantpilot.data.contracts import OHLCVBar, StockSymbol
from quantpilot.screener.multi_factor import MultiFactorRule
from quantpilot.screener.service import DailyHistory, ScreenDay
from quantpilot.screener.synthetic_universe import (
    BenchmarkPoint,
    SyntheticBenchmark,
    SyntheticMember,
    SyntheticUniverse,
)

_A, _B, _C = "600901.SH", "000901.SZ", "600902.SH"
_RULE = MultiFactorRule(top_k=1, ma_window=2, roc_period=1, atr_period=1)
_FREE = SingleStockConfig(
    initial_cash=D(1000), fee_bps=D(0), slippage_bps=D(0), enforce_price_limits=True
)


def _day(n: int) -> date:
    return date(2024, 1, 1) + timedelta(days=n)


def _history(
    code: str,
    *quotes: str | tuple[str, str] | None,
    factors: tuple[str, ...] | None = None,
) -> DailyHistory:
    symbol = StockSymbol.parse(code)
    rows = []
    for n, quote in enumerate(quotes, 1):
        if quote is None:
            continue
        opening, close = map(D, (quote, quote) if isinstance(quote, str) else quote)
        bar = OHLCVBar(
            symbol,
            _day(n),
            opening,
            max(opening, close),
            min(opening, close),
            close,
            2000,
            close * 2000,
        )
        rows.append(
            ScreenDay(
                bar.trade_date, close, bar.amount, bar, D(factors[n - 1]) if factors else None
            )
        )
    return DailyHistory(code, tuple(rows))


def test_rounded_fees_slippage_and_one_cent_cash_boundary() -> None:
    a = _history(_A, "9.5", "10", ("10", "9.5"), "9.5")
    b = _history(_B, "8", "8", "8.4", ("8", "8.4"))
    config = replace(
        _FREE, initial_cash=D("1006.01"), cost_mode=CostMode.A_SHARE_STANDARD, slippage_bps=D(10)
    )
    result = run_rotation((a, b), _RULE, rebalance_every=1, config=config)
    buy_a, sell_a, buy_b, pending = result.orders
    assert [d.targets for d in result.decisions] == [(_A,), (_B,), ()]
    assert [order.status.name for order in (buy_a, sell_a, buy_b)] == ["FILLED"] * 3
    assert (buy_a.signal_day, buy_a.attempt_day, buy_a.budget) == (_day(2), _day(3), D("1006.01"))
    assert buy_a.trade is not None and sell_a.trade is not None and buy_b.trade is not None
    assert (buy_a.trade.shares, buy_a.trade.fill_price, buy_a.trade.slippage) == (
        100,
        D("10.0100"),
        1,
    )
    assert (buy_a.trade.commission, buy_a.trade.transfer_fee, buy_a.trade.cash_after) == (
        5,
        D(".01"),
        0,
    )
    assert (sell_a.side, sell_a.trade.fill_price, sell_a.trade.slippage) == (
        Side.SELL,
        D("9.4905"),
        D(".95"),
    )
    assert (sell_a.trade.commission, sell_a.trade.transfer_fee, sell_a.trade.stamp_duty) == (
        5,
        D(".01"),
        D(".47"),
    )
    assert sell_a.trade.cash_after == buy_b.budget == D("943.57")
    assert (buy_b.trade.shares, buy_b.trade.fill_price, buy_b.trade.fees) == (100, D("8.008"), 5)
    assert (result.daily[2].equity, result.daily[2].traded_notional) == (950, 1001)
    assert (result.daily[-1].cash, result.daily[-1].equity, result.daily[-1].traded_notional) == (
        D("137.77"),
        D("977.77"),
        D("1749.85"),
    )
    assert (
        pending.status.name,
        pending.symbol,
        pending.signal_day,
        pending.attempt_day,
        pending.trade,
    ) == ("PENDING", _B, _day(4), None, None)
    with localcontext(prec=45):
        assert abs(
            result.relative.two_sided_turnover - (D(1001) / D("1006.01") + D("1749.85") / 950)
        ) < D("1e-30")

    short = run_rotation(
        (a, b), _RULE, rebalance_every=1, config=replace(config, initial_cash=D("1006.00"))
    )
    assert short.orders[0].status.name == "INSUFFICIENT_AT_OPEN"
    assert short.orders[0].trade is None and short.daily[2].positions == ()
    assert short.daily[2].cash == D("1006.00") and short.daily[2].traded_notional == 0


def test_limit_up_candidate_releases_budget_and_existing_target_is_not_churned() -> None:
    a = _history(_A, "10", "11", ("12.10", "11"), "11")
    b = _history(_B, "10", "10.50", ("10.50", "11"), "11.20")
    c = _history(_C, "10", "10.45", "10.50", "10.51")
    result = run_rotation(
        (a, b, c),
        replace(_RULE, top_k=2),
        rebalance_every=1,
        config=replace(_FREE, initial_cash=D("5000.01")),
    )
    blocked, buy_b, too_small, pending = result.orders
    assert [d.targets for d in result.decisions] == [(_A, _B), (_B, _C), (_B, _C)]
    assert (blocked.symbol, blocked.status.name, blocked.budget, blocked.trade) == (
        _A,
        "LIMIT_UP_BLOCKED",
        D("2500.00"),
        None,
    )
    assert (buy_b.symbol, buy_b.status.name, buy_b.budget) == (_B, "FILLED", D("5000.01"))
    assert buy_b.trade is not None and buy_b.trade.shares == 400
    assert (too_small.symbol, too_small.status.name, too_small.budget) == (
        _C,
        "INSUFFICIENT_AT_OPEN",
        D("800.01"),
    )
    assert pending.symbol == _C and pending.status.name == "PENDING" and pending.attempt_day is None
    assert result.daily[2].cash == result.daily[3].cash == D("800.01")
    assert result.daily[2].traded_notional == 4200 and result.daily[3].traded_notional == 0
    assert [d.positions[0].shares for d in result.daily[2:]] == [400, 400]


@pytest.mark.parametrize(
    ("blocked_quote", "expected_status", "expected_mark"),
    [
        (None, "SUSPENDED_AT_OPEN", "9.9"),
        (("8.91", "9"), "LIMIT_DOWN_BLOCKED", "9"),
        (("8.91", "8.91"), "LIMIT_DOWN_BLOCKED", "8.91"),
    ],
)
def test_failed_sell_keeps_position_and_cash_and_never_retries_without_a_new_decision(
    blocked_quote: tuple[str, str] | None, expected_status: str, expected_mark: str
) -> None:
    a = _history(_A, "9", "10", "10", "9.9", blocked_quote, "8.95", ("9", "9.3"))
    b = _history(_B, "8", "8", "8", "8.8", "8.8", "8.9", ("8.01", "9"))
    result = run_rotation((a, b), _RULE, rebalance_every=2, config=_FREE)
    buy_a, rejected_sell, rejected_buy, sell_a, buy_b = result.orders
    assert [d.as_of for d in result.decisions] == [_day(2), _day(4), _day(6)]
    assert buy_a.trade is not None and buy_a.trade.fill_day == _day(3)
    assert (rejected_sell.symbol, rejected_sell.status.name, rejected_sell.trade) == (
        _A,
        expected_status,
        None,
    )
    assert (rejected_buy.symbol, rejected_buy.status.name, rejected_buy.budget) == (
        _B,
        "INSUFFICIENT_AT_OPEN",
        0,
    )
    assert rejected_sell.attempt_day == rejected_buy.attempt_day == _day(5)
    day_five, day_six, day_seven = result.daily[4:]
    (holding,) = day_five.positions
    assert (str(holding.symbol), holding.shares, holding.mark, holding.suspended) == (
        _A,
        100,
        D(expected_mark),
        blocked_quote is None,
    )
    assert day_five.cash == day_six.cash == day_five.traded_notional == day_six.traded_notional == 0
    assert day_five.equity == D(expected_mark) * 100 and day_six.equity == 895
    assert sell_a.signal_day == buy_b.signal_day == _day(6)
    assert sell_a.attempt_day == buy_b.attempt_day == _day(7)
    assert sell_a.trade is not None and sell_a.trade.cash_after == buy_b.budget == 900
    # B opens at its own lower limit. This only blocks a sell, and its buy fills for 801.
    assert buy_b.trade is not None and buy_b.trade.open_price == D("8.01")
    assert (day_seven.cash, day_seven.equity, day_seven.traded_notional) == (99, 999, 1701)


@pytest.mark.parametrize("observed", [False, True])
def test_explicit_ex_date_posts_before_open_and_index_path_is_independent(observed: bool) -> None:
    a = _history(_A, "9", "10", ("10", "10.20"), "5" if observed else None)
    b = _history(_B, "8", "8", "8.8", "9")
    action = CorporateAction(_day(4), D(2), D(".20"))
    index = SyntheticBenchmark(
        tuple(
            BenchmarkPoint(_day(n), D(close))
            for n, close in ((1, 100), (2, 110), (3, 100), (5, 105))
        )
    )
    pool = SyntheticUniverse(
        (SyntheticMember(a, "合成", (action,)), SyntheticMember(b, "合成", ())), index
    )
    result = run_rotation(pool, _RULE, rebalance_every=1, config=_FREE)
    assert tuple(d.day for d in result.daily) == tuple(_day(n) for n in range(1, 6))
    assert tuple(d.benchmark_equity for d in result.daily) == (1000, 1100, 1000, 1000, 1050)
    assert tuple(d.equity for d in result.daily) == (1000, 1000, 1020, 1020, 1020)
    ((symbol, posting),) = result.postings
    assert str(symbol) == _A and posting.action == action
    assert (posting.shares_before, posting.shares_after, posting.cash_dividend) == (100, 200, 20)
    sale, purchase = result.orders[1:3]
    assert (sale.signal_day, sale.attempt_day, purchase.attempt_day) == (_day(3), _day(4), _day(4))
    day_four, day_five = result.daily[-2:]
    if observed:
        assert sale.trade is not None and purchase.trade is not None
        assert (sale.trade.shares, sale.trade.open_price, sale.trade.cash_after) == (200, 5, 1020)
        assert purchase.trade.shares == 100 and day_four.cash == 120
        assert day_four.traded_notional == 1900
    else:
        assert sale.status.name == "SUSPENDED_AT_OPEN" and sale.trade is None
        assert purchase.status.name == "INSUFFICIENT_AT_OPEN" and purchase.budget == 20
        assert day_four.cash == 20 and day_four.traded_notional == 0
        (position,) = day_four.positions
        assert (position.shares, position.mark, position.suspended) == (200, 5, True)
    assert day_five.positions[0].mark == day_four.positions[0].mark
    assert day_five.positions[0].suspended and day_five.traded_notional == 0


def test_appending_future_prices_factors_and_actions_preserves_the_realized_prefix() -> None:
    a = _history(_A, "9", "10", ("10", "10.2"), "5", "5.3", factors=("1", "1", "1", "2.04", "2.04"))
    b = _history(_B, "8", "8", "8.8", "9", ("9", "8.40"), factors=("1",) * 5)
    action = CorporateAction(_day(4), D(2), D(".20"))
    pool = SyntheticUniverse(
        (SyntheticMember(a, "合成", (action,)), SyntheticMember(b, "合成", ())),
        SyntheticBenchmark(tuple(BenchmarkPoint(_day(n), D(100 + n)) for n in range(1, 6))),
    )
    rule = replace(_RULE, signal_mode=SignalMode.DYNAMIC_QFQ)
    full = run_rotation(pool, rule, rebalance_every=1, config=_FREE)
    assert full.postings and any(o.trade is not None for o in full.orders)
    for n in range(1, 5):
        cutoff = _day(n)
        members = tuple(
            replace(
                m,
                history=replace(
                    m.history, rows=tuple(r for r in m.history.rows if r.trade_date <= cutoff)
                ),
                corporate_actions=tuple(a for a in m.corporate_actions if a.ex_date <= cutoff),
            )
            for m in pool.members
        )
        short_pool = SyntheticUniverse(members, SyntheticBenchmark(pool.benchmark.points[:n]))
        short = run_rotation(short_pool, rule, rebalance_every=1, config=_FREE)
        assert short.daily == full.daily[:n]
        assert short.decisions == tuple(d for d in full.decisions if d.as_of <= cutoff)
        assert tuple(o for o in short.orders if o.attempt_day is not None) == tuple(
            o for o in full.orders if o.attempt_day is not None and o.attempt_day <= cutoff
        )
        assert short.postings == tuple(p for p in full.postings if p[1].action.ex_date <= cutoff)


def test_personal_benchmark_excludes_late_entrants_and_changes_only_attribution() -> None:
    a = _history(_A, "10", "9", "9")
    b = _history(_B, "20", "20", "22")
    c = _history(_C, None, "1", "10")
    pool = (a, b, c)
    equal = run_rotation(pool, _RULE, rebalance_every=1, config=_FREE)
    chosen = run_rotation(pool, _RULE, rebalance_every=1, config=_FREE, benchmark_code=_B)
    assert [d.benchmark_equity for d in equal.daily] == [1000, 950, 1000]
    assert [d.benchmark_equity for d in chosen.daily] == [1000, 1000, 1100]
    assert [d.equity for d in equal.daily] == [d.equity for d in chosen.daily] == [1000] * 3
    assert equal.decisions == chosen.decisions and equal.orders == chosen.orders
    assert equal.relative.cumulative_excess == (0, D(".05"), 0)
    assert chosen.relative.cumulative_excess == (0, 0, D("-.1"))
    assert equal.max_drawdown == chosen.max_drawdown == chosen.benchmark_max_drawdown == 0
    assert equal.benchmark_max_drawdown == D(".05")
    assert equal.performance.annualized_return == equal.benchmark_performance.annualized_return == 0
    with localcontext(prec=45):
        # Equal weight active returns are 1/20 and -1/19. B-only active returns are 0 and -.1.
        assert abs(equal.relative.information_ratio + D(504).sqrt() / 78) < D("1e-30")
        assert abs(chosen.relative.information_ratio + D(126).sqrt()) < D("1e-30")
        assert abs(chosen.relative.annualized_excess - (1 - D("1.1") ** 126)) < D("1e-27")

    with pytest.raises(BacktestError):
        run_rotation(pool, _RULE, benchmark_code=_C)
    with pytest.raises(BacktestError):
        run_rotation(pool, _RULE, benchmark_code="600903.SH")
    with pytest.raises(BacktestError):
        run_rotation(
            pool, _RULE, benchmark_code=SyntheticBenchmark((BenchmarkPoint(_day(1), D(100)),))
        )


@pytest.mark.parametrize(
    ("quote", "reason"), [(None, "SUSPENDED_AT_OPEN"), ("12.10", "LIMIT_UP_BLOCKED")]
)
def test_suspended_or_locked_buy_passes_cash_to_next_rank(quote: str | None, reason: str) -> None:
    a = _history(_A, "10", "11", quote)
    b = _history(_B, "10", "10.50", "10.50")
    result = run_rotation(
        (a, b), replace(_RULE, top_k=2), config=replace(_FREE, initial_cash=D("4000.01"))
    )
    reject, fill = result.orders
    assert (reject.status.name, reject.budget, reject.trade) == (reason, D(2000), None)
    assert fill.trade is not None and fill.trade.shares == 300
    assert fill.budget == D("4000.01") and result.daily[-1].cash == D("850.01")
    assert result.order_counts[reject.status] == result.order_counts[fill.status] == 1


def test_private_equal_weight_rights_keep_benchmark_continuous_during_suspension() -> None:
    a = _history(_A, "10.20", None, "5")
    b = _history(_B, "8", "8", "8")
    action = CorporateAction(_day(2), D(2), D(".20"))
    result = run_rotation((a, b), _RULE, config=_FREE, corporate_actions={_A: (action,)})
    assert tuple(d.benchmark_equity for d in result.daily) == (1000, 1000, 1000)
    assert result.relative.information_ratio is None
