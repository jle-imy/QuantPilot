"""State machine, risk failures and actual open liquidity, without mock fills."""

from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

import pytest
from backtest_cases import DAY, FREE, SYMBOL, UNLIMITED, Schedule, source
from test_backtest_ledger import order

from quantpilot.backtest.contracts import (
    BacktestConfig,
    BacktestError,
    CancelRequest,
    CostSpec,
    EventTime,
    Intent,
    OpenCapacity,
    Phase,
    RiskSpec,
    Side,
    Status,
    transition,
)
from quantpilot.backtest.engine import run_backtest
from quantpilot.backtest.execution import price_fill

D = Decimal


@pytest.mark.parametrize("quantity", [True, 0, -1, 1.5, D(2), 10**9 + 1])
def test_invalid_intents(quantity):
    with pytest.raises(BacktestError):
        Intent(Side.BUY, quantity, "invalid")


@pytest.mark.parametrize(
    "field,value",
    [
        ("commission_rate", D("NaN")),
        ("minimum_commission", D("-.01")),
        ("fixed_fee", D(".001")),
        ("buy_fee_rate", 0.01),
        ("sell_fee_rate", D("Infinity")),
        ("slippage_rate", D(1)),
    ],
)
def test_invalid_cost_parameters(field, value):
    with pytest.raises(BacktestError):
        replace(FREE, **{field: value})


def test_same_close_fill_illegal_and_terminal_state_cannot_revive():
    accepted = order()
    with pytest.raises(BacktestError, match="decision"):
        price_fill(accepted, EventTime(DAY, Phase.FILL), D(10), 10, FREE, 1)
    at = EventTime(DAY + timedelta(days=2), Phase.FILL)
    filled = transition(accepted, Status.FILLED, at, "fill", 10)
    for status in Status:
        with pytest.raises(BacktestError):
            transition(filled, status, at, "illegal", 10)
    with pytest.raises(BacktestError):
        transition(accepted, Status.PARTIALLY_FILLED, at, "bad", 10)


@pytest.mark.parametrize("capacity,tradable,expected", [(3, True, 3), (0, True, 0), (10, False, 0)])
def test_partial_no_liquidity_and_suspended_synthetic_open(capacity, tradable, expected):
    cfg = BacktestConfig(
        D(1000),
        replace(FREE, minimum_commission=D(2)),
        UNLIMITED,
        capacities=(OpenCapacity(SYMBOL, DAY + timedelta(days=2), capacity, tradable),),
    )
    result = run_backtest((source(),), Schedule(((1, Side.BUY, 10),)), cfg)
    assert result.orders[0].status is Status.EXPIRED
    assert result.orders[0].filled_quantity == expected
    assert result.orders[0].remaining == 10 - expected
    assert result.ledger.cumulative_fees == (2 if expected else 0)
    assert len(result.fills) == bool(expected)


def test_cancel_before_open_and_terminal_end_expiry_charge_nothing():
    cfg = BacktestConfig(
        D(1000), CostSpec(), UNLIMITED, cancellations=(CancelRequest(1, DAY + timedelta(days=2)),)
    )
    result = run_backtest((source(),), Schedule(((1, Side.BUY, 10), (4, Side.BUY, 10))), cfg)
    assert [o.status for o in result.orders] == [Status.CANCELLED, Status.EXPIRED]
    assert not result.fills and result.ledger.cash == 1000
    with pytest.raises(BacktestError, match="pending"):
        run_backtest((source(),), Schedule(()), cfg)


@pytest.mark.parametrize(
    "risk,reason",
    [
        (replace(UNLIMITED, max_order_notional=D(50)), "max_order_notional"),
        (replace(UNLIMITED, minimum_cash=D(950)), "minimum_cash"),
        (replace(UNLIMITED, max_single_weight=D(".1")), "max_single_weight"),
        (replace(UNLIMITED, max_gross_weight=D(".1")), "max_gross_weight"),
    ],
)
def test_rejected_risk_has_reason_no_fee_no_mutation(risk, reason):
    result = run_backtest(
        (source(),), Schedule(((1, Side.BUY, 10),)), BacktestConfig(D(1000), FREE, risk)
    )
    assert result.orders[0].status is Status.REJECTED
    assert result.orders[0].reason == reason
    assert result.ledger.cash == 1000 and not result.fills


def test_fee_insufficient_cash_rechecked_at_open_and_lot_rejected():
    cfg = BacktestConfig(D(120), replace(FREE, fixed_fee=D(".01")), UNLIMITED)
    result = run_backtest((source(),), Schedule(((1, Side.BUY, 10),)), cfg)
    assert result.orders[0].reason == "insufficient_cash_including_fees"
    result = run_backtest((source(),), Schedule(((1, Side.BUY, 10),)), replace(cfg, lot_size=3))
    assert result.orders[0].reason == "lot_size"
    result = run_backtest((source(),), Schedule(((1, Side.SELL, 1),)), cfg)
    assert result.orders[0].reason == "insufficient_sellable_quantity"


def test_buy_and_sell_slippage_adverse_and_not_charged_twice():
    result = run_backtest(
        (source(("10",) * 3),),
        Schedule(((1, Side.BUY, 10), (2, Side.SELL, 10))),
        BacktestConfig(D(1000), replace(FREE, slippage_rate=D(".01")), UNLIMITED),
    )
    assert [f.price for f in result.fills] == [D("10.1"), D("9.9")]
    assert [f.slippage_cost for f in result.fills] == [D(1), D(1)]
    assert result.ledger.cash == 998 and result.ledger.cumulative_fees == 0


@pytest.mark.parametrize(
    "change",
    [
        dict(default_capacity=-1),
        dict(lot_size=True),
        dict(initial_cash=D(0)),
        dict(initial_cash=D("1.001")),
        dict(version="future"),
    ],
)
def test_invalid_config(change):
    with pytest.raises(BacktestError):
        BacktestConfig(**change)


def test_max_positions_and_stable_shared_cash_competition():
    sources = (source(), source(symbol="000000.SZ"))
    strategy = Schedule(((1, Side.BUY, 10),))
    cfg = BacktestConfig(D(1000), FREE, replace(UNLIMITED, max_positions=1))
    result = run_backtest(sources, strategy, cfg)
    assert result.orders[1].reason == "max_positions"
    result = run_backtest(sources, strategy, replace(cfg, initial_cash=D(150), risk=UNLIMITED))
    assert result.fills[0].symbol == SYMBOL
    assert result.orders[1].reason == "insufficient_cash_including_fees"
    assert result == run_backtest(
        tuple(reversed(sources)), strategy, replace(cfg, initial_cash=D(150), risk=UNLIMITED)
    )


def test_risk_contract_rejects_leverage_and_invalid_limits():
    for change in (
        dict(max_single_weight=D("1.1")),
        dict(max_gross_weight=D(-1)),
        dict(max_positions=True),
        dict(minimum_cash=D(".001")),
    ):
        with pytest.raises(BacktestError):
            RiskSpec(**change)
