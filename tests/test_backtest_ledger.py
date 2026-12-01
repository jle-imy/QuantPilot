"""Independent cent-by-cent references and failed-event atomicity."""

from dataclasses import replace
from datetime import timedelta
from decimal import ROUND_DOWN, Decimal, Inexact, localcontext

import pytest
from backtest_cases import DAY, FREE, SYMBOL, UNLIMITED, Schedule, source

from quantpilot.backtest.contracts import (
    BacktestConfig,
    BacktestError,
    CostSpec,
    EventTime,
    Ledger,
    Mark,
    Order,
    Phase,
    Side,
    Status,
    transition,
)
from quantpilot.backtest.engine import audit_result, metrics, run_backtest
from quantpilot.backtest.execution import apply_fill, price_fill, value_ledger

D = Decimal


def order(index=1, side=Side.BUY, quantity=10, day=DAY):
    result = Order(
        index, SYMBOL, side, quantity, EventTime(day, Phase.DECIDE), EventTime(day, Phase.SUBMIT)
    )
    result = transition(result, Status.SUBMITTED, result.updated_at, "test")
    return transition(result, Status.ACCEPTED, result.updated_at, "test")


def test_hand_ledger_buy_partial_sell_full_sell_exact_cents():
    # 10 shares at 12: 120+2 commission+1 fixed+1.20 buy fee = 124.20 basis.
    # Sell 4 at 11: net 44-2-1-.88=40.12, allocated basis49.68, realized=-9.56.
    # Sell remaining6 at14: net84-2-1-1.68=79.32, basis74.52, realized delta=4.80.
    costs = CostSpec(D(".01"), D(2), D(1), D(".01"), D(".02"), D(0))
    result = run_backtest(
        (source(),),
        Schedule(((1, Side.BUY, 10), (2, Side.SELL, 4), (3, Side.SELL, 6))),
        BacktestConfig(D(1000), costs, UNLIMITED),
    )
    assert [v.cash for v in result.curve] == list(map(D, ("1000", "875.80", "915.92", "995.24")))
    assert [v.equity for v in result.curve] == list(map(D, ("1000", "995.80", "981.92", "995.24")))
    assert [v.unrealized_pnl for v in result.curve] == list(map(D, ("0", "-4.20", "-8.52", "0")))
    assert result.ledger.realized_pnl == D("-4.76")
    assert result.ledger.cumulative_fees == D("12.76")
    assert not result.ledger.positions
    assert metrics(result)["turnover"] == "0.248"
    assert D(metrics(result)["max_drawdown"]) == D(".01808")
    audit_result(result)


def test_proportional_cost_rounding_last_sale_takes_residual():
    cfg = BacktestConfig(D(100), replace(FREE, fixed_fee=D(".01")), UNLIMITED)
    result = run_backtest(
        (source(("1",) * 5),),
        Schedule(((1, Side.BUY, 3), (2, Side.SELL, 1), (3, Side.SELL, 1), (4, Side.SELL, 1))),
        cfg,
    )
    assert result.ledger.cash == D("99.96")
    assert result.ledger.realized_pnl == D("-.04")
    assert not result.ledger.positions


def test_duplicate_fill_order_and_reversed_time_rejected_without_mutation():
    original = Ledger(D(1000), D(1000))
    fill = price_fill(order(), EventTime(DAY + timedelta(days=2), Phase.FILL), D(10), 10, FREE, 1)
    after = apply_fill(original, fill)
    for bad in (fill, replace(fill, fill_id=2), replace(fill, order_id=2)):
        with pytest.raises(BacktestError, match="duplicate"):
            apply_fill(after, bad)
    with pytest.raises(BacktestError, match="clock"):
        apply_fill(after, replace(fill, fill_id=2, order_id=2, at=EventTime(DAY, Phase.FILL)))
    assert original.cash == 1000 and not original.positions
    assert after.cash == 900 and after.quantity(SYMBOL) == 10


def test_insufficient_cash_fee_and_sell_quantity_are_atomic():
    original = Ledger(D(100), D(100))
    at = EventTime(DAY + timedelta(days=2), Phase.FILL)
    fill = price_fill(order(), at, D(10), 10, replace(FREE, fixed_fee=D(".01")), 1)
    with pytest.raises(BacktestError, match="cash"):
        apply_fill(original, fill)
    sell = price_fill(order(side=Side.SELL), at, D(10), 10, FREE, 1)
    with pytest.raises(BacktestError, match="sellable"):
        apply_fill(original, sell)
    assert original == Ledger(D(100), D(100))
    with pytest.raises(BacktestError, match="conservation"):
        Ledger(D(100), D(101))


def test_marks_missing_future_duplicate_and_forged_equity_rejected():
    result = run_backtest(
        (source(),), Schedule(((1, Side.BUY, 2),)), BacktestConfig(D(100), FREE, UNLIMITED)
    )
    at = result.curve[-1].at
    with pytest.raises(BacktestError, match="missing"):
        value_ledger(result.ledger, (), at)
    mark = Mark(SYMBOL, D(14), EventTime(at.day + timedelta(days=1), Phase.OPEN))
    with pytest.raises(BacktestError, match="future"):
        value_ledger(result.ledger, (mark,), at)
    mark = replace(mark, at=EventTime(at.day, Phase.CLOSE))
    with pytest.raises(BacktestError, match="duplicate"):
        value_ledger(result.ledger, (mark, mark), at)
    bad = replace(result, curve=result.curve[:-1] + (replace(result.curve[-1], equity=D(999)),))
    with pytest.raises(BacktestError, match="curve"):
        audit_result(bad)


def test_decimal_context_flags_inputs_and_result_are_unchanged():
    inputs = (source(),)
    cfg = BacktestConfig(D(1000), CostSpec(), UNLIMITED)
    strategy = Schedule(((1, Side.BUY, 10), (2, Side.SELL, 3)))
    expected = run_backtest(inputs, strategy, cfg)
    with localcontext() as ctx:
        ctx.prec = 3
        ctx.rounding = ROUND_DOWN
        ctx.traps[Inexact] = True
        before = ctx.flags.copy()
        actual = run_backtest(inputs, strategy, cfg)
        assert ctx.flags.copy() == before
        assert ctx.prec == 3 and ctx.rounding == ROUND_DOWN
    assert actual == expected
    assert actual.run_id == expected.run_id


@pytest.mark.parametrize("price,quantity", [(D(".0001"), 1), (D("1e12"), 10**9)])
def test_extreme_notional_zero_money_rejected_large_money_exact(price, quantity):
    at = EventTime(DAY + timedelta(days=2), Phase.FILL)
    if quantity == 1:
        with pytest.raises(BacktestError, match="notional"):
            price_fill(order(quantity=quantity), at, price, quantity, FREE, 1)
    else:
        fill = price_fill(order(quantity=quantity), at, price, quantity, FREE, 1)
        assert fill.notional == D("1e21")
