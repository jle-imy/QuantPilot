"""Inject inconsistent logs while leaving real fills, balances and curves untouched."""

import json
from dataclasses import replace
from decimal import Decimal

import pytest
from backtest_cases import FREE, UNLIMITED, Schedule, source

from quantpilot.backtest.contracts import BacktestConfig, BacktestError, Side
from quantpilot.backtest.engine import AuditEvent, audit_result, run_backtest
from quantpilot.research.contracts import canonical_json, content_hash


def result():
    return run_backtest(
        (source(),),
        Schedule(((1, Side.BUY, 10), (2, Side.SELL, 4))),
        BacktestConfig(Decimal(1000), FREE, UNLIMITED),
    )


def changed_log(original, events):
    events = tuple(replace(e, sequence=i + 1) for i, e in enumerate(events))
    changes = {"events": events}
    # Recompute any checksum: the structural audit must catch independently coherent hashes too.
    if hasattr(original, "event_hash"):
        changes["event_hash"] = content_hash(events)
    return replace(original, **changes)


@pytest.mark.parametrize("kind", ["fill", "order", "valuation", "open", "close", "decision"])
@pytest.mark.parametrize("operation", ["remove", "duplicate", "forge"])
def test_event_missing_duplicate_or_forged_rejected(kind, operation):
    original = result()
    events = list(original.events)
    index = next(i for i, e in enumerate(events) if e.kind == kind)
    if operation == "remove":
        events.pop(index)
    elif operation == "duplicate":
        events.insert(index, events[index])
    else:
        events[index] = replace(events[index], payload_json=canonical_json({"fabricated": True}))
    with pytest.raises(BacktestError):
        audit_result(changed_log(original, events))


@pytest.mark.parametrize(
    "payload", ["{}", "null", "[]", '{"x":1,"x":2}', '{"price":NaN}', '{"price":Infinity}', "{bad"]
)
def test_strict_event_json_rejected(payload):
    original = result()
    events = tuple(
        replace(e, payload_json=payload) if e.kind == "fill" else e for e in original.events
    )
    with pytest.raises(BacktestError):
        audit_result(changed_log(original, events))


def test_unknown_kind_and_fabricated_fill_on_zero_run():
    original = run_backtest((source(),))
    for kind in ("fill", "future_extension"):
        event = AuditEvent(1, original.events[0].at, kind, '{"fabricated":true}')
        with pytest.raises(BacktestError):
            audit_result(changed_log(original, (event,) + original.events))


def test_final_order_identity_duplicate_and_fields_rejected():
    original = result()
    for orders in (
        original.orders + (original.orders[0],),
        (replace(original.orders[0], reason="fabricated"),) + original.orders[1:],
    ):
        with pytest.raises(BacktestError):
            audit_result(replace(original, orders=orders))


@pytest.mark.parametrize(
    "kind,field,value",
    [
        ("fill", "notional", "1.00"),
        ("fill", "order_id", 999),
        ("fill", "symbol", "000000.SZ"),
        ("fill", "quantity", True),
        ("order", "status", "cancelled"),
        ("order", "order_id", 999),
        ("decision", "ledger_hash", "0" * 64),
        ("open", "capacity", True),
        ("valuation", "cash", "999.00"),
    ],
)
def test_typed_field_tampering_is_rejected_after_digest_recomputation(kind, field, value):
    original = result()
    events = list(original.events)
    index = next(i for i, event in enumerate(events) if event.kind == kind)
    payload = json.loads(events[index].payload_json)
    payload[field] = value
    events[index] = replace(events[index], payload_json=canonical_json(payload))
    with pytest.raises(BacktestError):
        audit_result(changed_log(original, events))


def test_sequence_boolean_and_clock_reversal_rejected():
    original = result()
    for event in (
        replace(original.events[0], sequence=True),
        replace(original.events[0], at=original.events[-1].at),
    ):
        events = (event,) + original.events[1:]
        with pytest.raises(BacktestError):
            audit_result(replace(original, events=events, event_hash=content_hash(events)))


def test_prediction_binding_rejected_even_if_research_fact_copy_is_changed():
    from test_backtest_causality import setup_prediction

    from quantpilot.backtest.strategies import BuiltinStrategy

    spec = setup_prediction()
    original = run_backtest(
        spec.dataset.sources, BuiltinStrategy("prediction"), prediction_spec=spec
    )
    for field in ("training_hash", "config_hash", "fit_cutoff", "known_prefix_hash"):
        events = list(original.events)
        index = next(i for i, event in enumerate(events) if event.kind == "prediction")
        payload = json.loads(events[index].payload_json)
        payload[field] = "1990-01-01" if field == "fit_cutoff" else "0" * 64
        events[index] = replace(events[index], payload_json=canonical_json(payload))
        changed = changed_log(original, events)
        changed = replace(
            changed,
            research_events=tuple(
                e for e in changed.events if e.kind in ("prediction", "training")
            ),
        )
        with pytest.raises(BacktestError):
            audit_result(changed)
