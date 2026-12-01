"""Independent M6 audit regressions, including failing pre-fix contract counterexamples."""

from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from fractions import Fraction

import pytest
from backtest_cases import DAY, FREE, SYMBOL, UNLIMITED, Schedule, source

from quantpilot.backtest.contracts import (
    BacktestConfig,
    BacktestError,
    CostSpec,
    EventTime,
    Fill,
    Ledger,
    Mark,
    Order,
    Phase,
    Side,
    Status,
    transition,
)
from quantpilot.backtest.engine import audit_result, run_backtest
from quantpilot.backtest.execution import apply_fill, price_fill, value_ledger

D = Decimal


def accepted_order(index=1, quantity=100):
    order = Order(
        index,
        SYMBOL,
        Side.BUY,
        quantity,
        EventTime(DAY, Phase.DECIDE),
        EventTime(DAY, Phase.SUBMIT),
    )
    submitted = transition(order, Status.SUBMITTED, order.updated_at, "audit")
    return transition(submitted, Status.ACCEPTED, order.updated_at, "audit")


def direct_fill(price):
    # Reference may have arbitrary original precision; the execution price must be a tick.
    reference = min(price, D("1e12"))
    return Fill(
        1,
        1,
        SYMBOL,
        Side.BUY,
        100,
        EventTime(DAY + timedelta(days=2), Phase.FILL),
        reference,
        price,
        (price * 100).quantize(D(".01")),
        D(0),
        D(0),
        D(0),
        ((price - reference) * 100).quantize(D(".01")),
    )


@pytest.mark.parametrize("price", [D(".00015"), D("10.00005")])
def test_fill_rejects_off_tick_execution_price(price):
    with pytest.raises(BacktestError):
        direct_fill(price)


@pytest.mark.parametrize("price", [D(".0001"), D("1.1e12")])
def test_fill_accepts_legal_execution_tick_boundaries(price):
    fill = direct_fill(price)
    assert fill.price == price


@pytest.mark.parametrize("price", [D(0), D("-.0001"), D("1.100000000001e12")])
def test_fill_rejects_zero_negative_and_above_upper_price(price):
    with pytest.raises(BacktestError):
        direct_fill(price)


def test_apply_fill_revalidates_tampered_frozen_price_grid():
    fill = direct_fill(D(".0001"))
    object.__setattr__(fill, "reference_price", D(".00015"))
    object.__setattr__(fill, "price", D(".00015"))
    object.__setattr__(fill, "notional", D(".02"))
    ledger = Ledger(D(100), D(100))
    with pytest.raises(BacktestError):
        apply_fill(ledger, fill)
    assert ledger.cash == 100 and ledger.positions == ()


def test_audit_revalidates_tampered_frozen_fill_price_grid():
    result = run_backtest(
        (source(("10", "10")),),
        Schedule(((1, Side.BUY, 1),)),
        BacktestConfig(D(100), FREE, UNLIMITED),
    )
    # Same cent notional and slippage as before: only the forbidden price grid changes.
    object.__setattr__(result.fills[0], "price", D("10.00005"))
    object.__setattr__(result.fills[0], "reference_price", D("10.00005"))
    with pytest.raises(BacktestError):
        audit_result(result)


@pytest.mark.parametrize(
    "before", [EventTime(DAY, Phase.MARK), EventTime(DAY + timedelta(days=2), Phase.OPEN)]
)
def test_value_ledger_rejects_time_before_last_applied_fill(before):
    fill = price_fill(
        accepted_order(quantity=1),
        EventTime(DAY + timedelta(days=2), Phase.FILL),
        D(10),
        1,
        FREE,
        1,
    )
    ledger = apply_fill(Ledger(D(100), D(100)), fill)
    mark = Mark(SYMBOL, D(10), EventTime(DAY, Phase.CLOSE))
    with pytest.raises(BacktestError):
        value_ledger(ledger, (mark,), before)


def test_value_ledger_accepts_equal_last_fill_time_and_later_mark():
    at = EventTime(DAY + timedelta(days=2), Phase.FILL)
    fill = price_fill(accepted_order(quantity=1), at, D(10), 1, FREE, 1)
    ledger = apply_fill(Ledger(D(100), D(100)), fill)
    mark = Mark(SYMBOL, D(10), EventTime(at.day, Phase.OPEN))
    assert value_ledger(ledger, (mark,), at).equity == 100
    assert value_ledger(ledger, (mark,), EventTime(at.day, Phase.MARK)).equity == 100


@pytest.mark.parametrize(
    "costs,risk,quantity,reason",
    [
        (FREE, replace(UNLIMITED, max_single_weight=D(".1")), 20, "max_single_weight"),
        (replace(FREE, fixed_fee=D(".01")), UNLIMITED, 100, "insufficient_cash_including_fees"),
        (
            replace(FREE, fixed_fee=D(1)),
            replace(UNLIMITED, minimum_cash=D(800)),
            20,
            "minimum_cash",
        ),
    ],
)
def test_risk_violations_rejected_at_known_close_submission(costs, risk, quantity, reason):
    result = run_backtest(
        (source(("10", "10")),),
        Schedule(((1, Side.BUY, quantity),)),
        BacktestConfig(D(1000), costs, risk),
    )
    order = result.orders[0]
    assert order.status is Status.REJECTED and order.reason == reason
    assert order.updated_at == EventTime(DAY, Phase.SUBMIT)
    assert result.ledger.cash == 1000 and not result.fills


def test_future_open_change_preserves_prior_submission_decision():
    config = BacktestConfig(D(1000), FREE, replace(UNLIMITED, max_single_weight=D(".1")))
    outputs = tuple(
        run_backtest((source(("10", opening)),), Schedule(((1, Side.BUY, 20),)), config)
        for opening in ("1", "100")
    )
    # A future cheap open cannot rescue a submission already exceeding known-close weight.
    assert all(result.orders[0].updated_at == EventTime(DAY, Phase.SUBMIT) for result in outputs)
    assert outputs[0].orders[0] == outputs[1].orders[0]
    prefixes = tuple(tuple(e for e in r.events if e.at.day == DAY) for r in outputs)
    assert prefixes[0] == prefixes[1]


def test_independent_fraction_cost_and_realized_reference():
    costs = CostSpec(D(".01"), D(2), D(1), D(".01"), D(".02"), D(0))
    result = run_backtest(
        (source(),),
        Schedule(((1, Side.BUY, 10), (2, Side.SELL, 4), (3, Side.SELL, 6))),
        BacktestConfig(D(1000), costs, UNLIMITED),
    )
    # Reference algebra is exact rational arithmetic and does not call production helpers.
    buy_basis = Fraction(120) + 2 + 1 + Fraction(120, 100)
    first_net = Fraction(44) - 2 - 1 - Fraction(88, 100)
    first_allocated = buy_basis * Fraction(4, 10)
    last_net = Fraction(84) - 2 - 1 - Fraction(168, 100)
    expected_realized = first_net - first_allocated + last_net - (buy_basis - first_allocated)
    assert Fraction(result.ledger.realized_pnl) == expected_realized == Fraction(-476, 100)
    assert Fraction(result.ledger.cash) == 1000 + expected_realized
