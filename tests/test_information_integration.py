"""M5/M6 causal counterexamples using original price/label/execution paths."""

import json
from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from quantpilot.backtest.contracts import BacktestConfig, EventTime, Phase, RiskSpec
from quantpilot.backtest.engine import audit_result, run_backtest
from quantpilot.data.contracts import DateRange
from quantpilot.information.clock import SyntheticInformationClock
from quantpilot.information.contracts import (
    InformationError,
    PermissionState,
    SourcePolicy,
    SourceSpec,
    text_hash,
)
from quantpilot.information.research import (
    EVENT_COLUMNS,
    audit_information_dataset,
    audit_information_fold,
    build_information_dataset,
    build_information_fold,
)
from quantpilot.information.store import InformationStore, append_events
from quantpilot.information.strategy import InformationStrategy, audit_information_backtest
from quantpilot.information.synthetic import instant, synthetic_event, synthetic_store
from quantpilot.research.dataset import build_dataset
from quantpilot.research.synthetic import synthetic_sources


def fold_for(dataset):
    return build_information_fold(
        dataset,
        fold_id="valid",
        role="validation",
        train_start=date(2020, 1, 1),
        evaluation_range=DateRange(date(2020, 4, 10), date(2020, 5, 18)),
    )


@pytest.fixture(scope="module")
def base():
    return build_dataset(synthetic_sources(observations=80))


def test_research_preserves_seven_columns_and_strict_label_availability(base):
    dataset = build_information_dataset(
        base, synthetic_store("decision"), window_seconds=30 * 86400
    )
    assert dataset.columns == base.feature_spec.columns + EVENT_COLUMNS
    assert len(dataset.columns) == 14
    for original, row in zip(base.samples, dataset.rows, strict=True):
        assert row.key == original.key
        assert row.feature_values[:7] == original.feature_values
        assert row.decision_time.hour == 16
    assert dataset.rows[0].evidence.net_score == 1
    assert dataset.rows[1].evidence.net_score == 1  # Jan 3 17:00 correction unavailable at 16:00.
    assert dataset.rows[2].evidence.net_score == -1
    fold = fold_for(dataset)
    assert all(
        s.label_available_at < fold.base.training.fit_cutoff for s in fold.base.training.samples
    )
    assert all(s.label_end <= fold.base.evaluation_range.end for s in fold.base.evaluation)
    assert {r.key for r in fold.training}.isdisjoint(r.key for r in fold.evaluation)
    audit_information_fold(dataset, fold)


def test_future_append_and_perturbation_preserve_historical_training(base):
    store = synthetic_store("decision")
    future = synthetic_event(3, "future", instant(day=20), "SYN_NEG")
    # A genuinely future date relative to every sample, not merely a future source publication.
    future = replace(
        future,
        received_at=future.received_at.replace(year=2021),
        mappings=tuple(
            replace(m, available_at=m.available_at.replace(year=2021)) for m in future.mappings
        ),
    )
    first = build_information_dataset(base, store)
    extended = build_information_dataset(base, append_events(store, (future,)))
    changed = replace(future, content="SYN_POS", content_hash=store.events[0].content_hash)
    perturbed = build_information_dataset(base, append_events(store, (changed,)))
    assert first.rows == extended.rows == perturbed.rows
    assert first.dataset_hash == extended.dataset_hash == perturbed.dataset_hash
    assert fold_for(first).training_hash == fold_for(extended).training_hash
    assert fold_for(first).training_hash == fold_for(perturbed).training_hash


def test_used_revision_changes_identity_and_forged_rows_fail_audit(base):
    store = synthetic_store("decision")
    dataset = build_information_dataset(base, store, window_seconds=30 * 86400)
    changed_event = replace(
        store.events[1], content="SYN_POS", content_hash=store.events[0].content_hash
    )
    changed = build_information_dataset(
        base,
        InformationStore(store.sources, (store.events[0], changed_event)),
        window_seconds=30 * 86400,
    )
    assert changed.dataset_hash != dataset.dataset_hash
    forged = replace(
        dataset.rows[0], feature_values=(Decimal(999),) + dataset.rows[0].feature_values[1:]
    )
    with pytest.raises(InformationError, match="reconstruction"):
        audit_information_dataset(replace(dataset, rows=(forged,) + dataset.rows[1:]))
    with pytest.raises(InformationError, match="reconstruction"):
        audit_information_dataset(replace(dataset, rows=dataset.rows[1:]))
    fold = fold_for(dataset)
    with pytest.raises(InformationError, match="partition"):
        audit_information_fold(dataset, replace(fold, training=fold.training[1:]))


@pytest.mark.parametrize("permission", [PermissionState.PENDING, PermissionState.DENIED])
def test_unresolved_training_policy_rejected(base, permission):
    store = synthetic_store()
    sources = (
        replace(store.sources[0], policy=SourcePolicy(training=permission)),
    ) + store.sources[1:]
    with pytest.raises(InformationError, match="permission"):
        build_information_dataset(base, InformationStore(sources, store.events))


@pytest.mark.parametrize("phase", [Phase.OPEN, Phase.CLOSE, Phase.FILL, Phase.SUBMIT])
def test_clock_rejects_undefined_intraday_phases(phase):
    with pytest.raises(InformationError, match="DECIDE"):
        SyntheticInformationClock().at(EventTime(date(2020, 1, 1), phase))


def decisions(result, through):
    return tuple(
        event for event in result.events if event.kind == "decision" and event.at.day <= through
    )


def test_m6_future_correction_cannot_change_prior_orders_or_decisions():
    sources = synthetic_sources("flat", observations=5)
    store = synthetic_store("decision")
    original = InformationStore(store.sources, store.events[:1])
    kwargs = {"window_seconds": 30 * 86400}
    before = run_backtest(sources, InformationStrategy(original, **kwargs))
    after = run_backtest(sources, InformationStrategy(store, **kwargs))
    audit_result(before)
    audit_result(after)
    assert decisions(before, date(2020, 1, 3)) == decisions(after, date(2020, 1, 3))
    assert before.fills[0] == after.fills[0]
    assert after.fills[0].at.day == date(2020, 1, 3)
    assert after.fills[-1].at.day == date(2020, 1, 7)  # Jan 5 decision, next own open.
    assert str(after.fills[-1].side) == "sell"
    assert before.ledger != after.ledger
    assert store.events[0].content == "SYN_POS"


def test_m6_received_after_decision_waits_for_future_decision_and_open():
    store = synthetic_store("delay")  # Jan 1 20:00.
    result = run_backtest(
        synthetic_sources("flat", observations=4),
        InformationStrategy(store, window_seconds=5 * 86400),
    )
    assert result.fills[0].at.day == date(2020, 1, 5)
    first = json.loads(decisions(result, date(2020, 1, 1))[0].payload_json)
    assert first["intent"] is None
    audit_result(result)


def test_m6_original_submission_risk_still_rejects_signal():
    result = run_backtest(
        synthetic_sources("flat", observations=3),
        InformationStrategy(synthetic_store("decision")),
        BacktestConfig(risk=RiskSpec(max_single_weight=Decimal("0.01"))),
    )
    assert not result.fills
    assert any(order.reason == "max_single_weight" for order in result.orders)
    audit_result(result)


def test_empty_information_matches_original_no_trade_backtest():
    sources = synthetic_sources("flat", observations=3)
    old = run_backtest(sources)
    new = run_backtest(sources, InformationStrategy(InformationStore(())))
    assert old.ledger == new.ledger and old.curve == new.curve
    assert not new.orders


def test_evaluation_news_perturbation_does_not_change_training_hash(base):
    store = synthetic_store("decision")
    when = instant().replace(month=4, day=12)
    evaluation = synthetic_event(3, "evaluation-only", when, "SYN_NEG")
    first = build_information_dataset(base, append_events(store, (evaluation,)))
    changed_event = replace(evaluation, content="SYN_POS", content_hash=text_hash("SYN_POS"))
    second = build_information_dataset(base, append_events(store, (changed_event,)))
    left, right = fold_for(first), fold_for(second)
    assert first.dataset_hash != second.dataset_hash
    assert left.evaluation != right.evaluation
    assert left.training == right.training and left.training_hash == right.training_hash


def test_unused_future_source_does_not_change_training_identity(base):
    store = synthetic_store("decision")
    extended = InformationStore(
        store.sources + (SourceSpec("unused", "Future synthetic source"),), store.events
    )
    first, second = (
        build_information_dataset(base, store),
        build_information_dataset(base, extended),
    )
    assert first.dataset_hash == second.dataset_hash
    assert fold_for(first).training_hash == fold_for(second).training_hash


def test_ledger_consistency_cannot_hide_a_leaked_information_signal():
    from quantpilot.backtest.contracts import Intent, Side

    store = synthetic_store("delay")
    strategy = InformationStrategy(store, window_seconds=5 * 86400)
    sources = synthetic_sources("flat", observations=4)

    class DeliberatelyLeakingStrategy:
        identity = strategy.identity

        def decide(self, context):
            # Pretend the 20:00 receipt was already known at the first 16:00 decision.
            return Intent(Side.BUY, 10, "leaked") if len(context.history) == 1 else None

    leaked = run_backtest(sources, DeliberatelyLeakingStrategy())
    audit_result(leaked)  # Valid arithmetic is insufficient evidence of information causality.
    with pytest.raises(InformationError, match="causal information replay"):
        audit_information_backtest(leaked, sources, strategy)
    valid = run_backtest(sources, strategy)
    audit_information_backtest(valid, sources, strategy)


@pytest.mark.parametrize("seconds", [0, -1, True, 31622401])
def test_invalid_research_window_rejected(base, seconds):
    with pytest.raises(InformationError, match="window"):
        build_information_dataset(base, synthetic_store(), window_seconds=seconds)
