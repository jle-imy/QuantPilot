"""Fault injection across feature, training, decision and quote availability boundaries."""

import json
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

import pytest
from backtest_cases import DAY, FREE, SYMBOL, UNLIMITED, Schedule, source

from quantpilot.backtest.contracts import BacktestConfig, BacktestError, EventTime, Phase, Side
from quantpilot.backtest.engine import metrics, run_backtest
from quantpilot.backtest.predictions import PredictionSpec, ResearchReplay
from quantpilot.backtest.strategies import BuiltinStrategy
from quantpilot.research.contracts import (
    DISCLAIMER,
    ModelConfig,
    ModelKind,
    ResearchValidationError,
    canonical_json,
)
from quantpilot.research.dataset import build_dataset
from quantpilot.research.runner import ResearchRunSummary, run_research
from quantpilot.research.splits import make_expanding_plan
from quantpilot.research.synthetic import synthetic_sources
from quantpilot.research.verification import verify_run

D = Decimal


def setup_prediction(pattern="rule", symbols=1, lightgbm=False):
    data = build_dataset(synthetic_sources(pattern, observations=120, symbols=symbols))
    plan = make_expanding_plan(data, train_dates=50, validation_dates=20, folds=2, test_dates=30)
    configs = (ModelConfig(ModelKind.ZERO), ModelConfig(ModelKind.MEAN))
    if lightgbm:
        configs += (ModelConfig(ModelKind.LIGHTGBM, rounds=10),)
    summary = run_research(data, plan, configs)
    return PredictionSpec(
        data, plan, configs, summary, ModelKind.LIGHTGBM if lightgbm else ModelKind.MEAN
    )


def before(result, cutoff):
    return tuple(e for e in result.events if e.at.day < cutoff and e.at.phase is not Phase.FINAL)


def test_future_append_and_price_perturbation_preserve_all_past_events():
    original = source()
    cfg = BacktestConfig(D(1000), FREE, UNLIMITED)
    strategy = Schedule(((1, Side.BUY, 10), (3, Side.SELL, 5)))
    first = run_backtest((original,), strategy, cfg)
    extended = run_backtest((source(("10", "12", "11", "14", "2", "300")),), strategy, cfg)
    assert before(first, DAY + timedelta(days=7)) == before(extended, DAY + timedelta(days=7))
    changed = run_backtest((source(("10", "12", "90", "1")),), strategy, cfg)
    assert before(first, DAY + timedelta(days=4)) == before(changed, DAY + timedelta(days=4))
    assert first.input_hash != changed.input_hash


def test_current_day_high_low_close_and_volume_never_affect_open_fill():
    original = source()
    bars = list(original.data.bars)
    bars[1] = replace(bars[1], high=D(300), low=D(1), close=D(300), volume=0)
    changed = replace(original, data=replace(original.data, bars=tuple(bars)))
    cfg = BacktestConfig(D(1000), FREE, UNLIMITED)
    strategy = Schedule(((1, Side.BUY, 10),))
    a, b = (run_backtest((s,), strategy, cfg) for s in (original, changed))
    assert a.fills == b.fills
    assert a.fills[0].reference_price == D(12)  # Next OPEN, never decision close=10.
    assert a.fills[0].at.day > a.orders[0].decision_at.day


def test_context_contains_only_own_symbol_prefix_and_available_marks():
    class Inspect:
        identity = "prefix-inspector"

        def decide(self, context):
            assert context.history[-1].trade_date == context.at.day
            assert all(b.trade_date <= context.at.day for b in context.history)
            assert len({str(b.symbol) for b in context.history}) == 1
            assert all(m.at <= context.at for m in context.marks)
            assert not hasattr(context, "sources") and not hasattr(context, "dataset")
            return None

    run_backtest((source(), source(symbol="000000.SZ", offset=1)), Inspect())


def test_zero_constant_equity_and_hold_baseline_next_observation():
    sources = (source(),)
    cfg = BacktestConfig(D(1000), FREE, UNLIMITED)
    zero = run_backtest(sources, BuiltinStrategy(), cfg)
    assert not zero.orders and not zero.fills and zero.ledger.cash == 1000
    assert all(v.equity == 1000 for v in zero.curve)
    assert D(metrics(zero)["max_drawdown"]) == 0 and metrics(zero)["sharpe"] is None
    hold = run_backtest(sources, BuiltinStrategy("hold", D(".1")), cfg)
    assert len(hold.fills) == 1 and hold.fills[0].quantity == 10
    assert hold.fills[0].price == 12 and hold.ledger.cash == 880


def test_irregular_dates_fill_only_own_next_record_and_stale_marks_explicit():
    result = run_backtest(
        (source(), source(symbol="000000.SZ", offset=1)),
        Schedule(((1, Side.BUY, 1),)),
        BacktestConfig(D(1000), FREE, UNLIMITED),
    )
    assert [(f.symbol, f.at.day) for f in result.fills] == [
        (SYMBOL, DAY + timedelta(days=2)),
        ("000000.SZ", DAY + timedelta(days=3)),
    ]
    assert SYMBOL in result.curve[-1].stale_symbols


def test_shallow_m5_container_is_not_a_valid_import():
    spec = setup_prediction()
    shallow = ResearchRunSummary(
        canonical_json(
            {"schema": "quantpilot.research-run.v1", "is_synthetic": True, "disclaimer": DISCLAIMER}
        )
    )
    with pytest.raises(ResearchValidationError, match="replay"):
        verify_run(shallow, spec.dataset, spec.plan, spec.configs)


@pytest.mark.parametrize("field", ["predicted", "training_hash", "fit_cutoff", "dataset_hash"])
def test_forged_m5_record_cannot_drive_strategy(field):
    spec = setup_prediction()
    record = json.loads(spec.summary.record_json)
    if field == "predicted":
        record["folds"][0]["models"][1]["predictions"][0]["predicted"] = "999"
    elif field == "dataset_hash":
        record[field] = "0" * 64
    else:
        record["folds"][0][field] = "forged"
    changed = replace(spec, summary=ResearchRunSummary(canonical_json(record)))
    with pytest.raises(ResearchValidationError, match="replay"):
        run_backtest(spec.dataset.sources, BuiltinStrategy("prediction"), prediction_spec=changed)


def test_wrong_source_wrong_model_and_missing_prediction_rejected():
    spec = setup_prediction()
    with pytest.raises(BacktestError, match="sources"):
        run_backtest(synthetic_sources("noise", observations=120), prediction_spec=spec)
    with pytest.raises(BacktestError, match="selected"):
        run_backtest(
            spec.dataset.sources, prediction_spec=replace(spec, selected=ModelKind.LIGHTGBM)
        )
    with pytest.raises(BacktestError, match="requires verified"):
        run_backtest(spec.dataset.sources, BuiltinStrategy("prediction"))


def test_predictions_match_m5_oos_values_and_do_not_depend_on_future_label_eligibility():
    spec = setup_prediction()
    result = run_backtest(spec.dataset.sources, BuiltinStrategy("prediction"), prediction_spec=spec)
    rows = [json.loads(e.payload_json) for e in result.events if e.kind == "prediction"]
    lookup = {(r["feature_at"]["day"], r["symbol"]): r for r in rows}
    for fold in spec.summary.as_dict()["folds"]:
        for p in fold["models"][1]["predictions"]:
            event = lookup[(p["feature_date"], p["symbol"])]
            assert event["value"] == p["predicted"]
            assert event["model_hash"] == fold["models"][1]["fit"]["model_hash"]
            assert event["max_training_label_available"] < event["trained_at"]["day"]
            assert "actual" not in event and "label" not in event
    # Final h rows have no available evaluation labels, but still get causal forecasts.
    assert (spec.dataset.samples[-1].feature_date.isoformat(), SYMBOL) in lookup
    assert result == run_backtest(
        spec.dataset.sources, BuiltinStrategy("prediction"), prediction_spec=spec
    )


def test_m5_future_test_perturbation_cannot_change_previous_events_or_test_training():
    spec = setup_prediction()
    cutoff = spec.plan.test_range.start
    original = spec.dataset.sources[0]
    bars = tuple(
        replace(b, open=b.open * 2, high=b.high * 2, low=b.low * 2, close=b.close * 2)
        if b.trade_date >= cutoff
        else b
        for b in original.data.bars
    )
    data = build_dataset((replace(original, data=replace(original.data, bars=bars)),))
    changed = replace(spec, dataset=data, summary=run_research(data, spec.plan, spec.configs))
    a = run_backtest(spec.dataset.sources, BuiltinStrategy("prediction"), prediction_spec=spec)
    b = run_backtest(data.sources, BuiltinStrategy("prediction"), prediction_spec=changed)
    assert before(a, cutoff) == before(b, cutoff)

    def train(r):
        return next(e for e in r.events if e.kind == "training" and e.at.day == cutoff)

    assert train(a) == train(b)


def test_prediction_future_availability_and_cursor_rejected():
    spec = setup_prediction()
    feed = ResearchReplay(spec.dataset.sources, spec)
    day = spec.plan.validation_ranges[0].start
    feed.start_day(day)
    prediction = feed.publish(SYMBOL, day, "known-prefix")
    assert prediction is not None
    with pytest.raises(BacktestError, match="availability"):
        replace(
            prediction, available_at=EventTime(day + timedelta(days=1), Phase.PREDICT)
        ).validate_for(SYMBOL, EventTime(day, Phase.DECIDE))
    with pytest.raises(BacktestError, match="cursor"):
        feed.publish(SYMBOL, day, "known-prefix")


def test_real_lightgbm_replay_is_causal_and_reproducible():
    spec = setup_prediction(lightgbm=True)
    result = run_backtest(spec.dataset.sources, BuiltinStrategy("prediction"), prediction_spec=spec)
    assert any(e.kind == "prediction" for e in result.events)
    assert result == run_backtest(
        spec.dataset.sources, BuiltinStrategy("prediction"), prediction_spec=spec
    )
