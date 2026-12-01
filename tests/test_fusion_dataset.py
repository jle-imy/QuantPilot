"""Common rows, source reconstruction and training-only event identities."""

from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

import pytest

from quantpilot.data.contracts import DateRange
from quantpilot.fusion.contracts import FusionError
from quantpilot.fusion.dataset import (
    audit_fusion_dataset,
    audit_fusion_fold,
    build_fusion_dataset,
    build_fusion_fold,
)
from quantpilot.fusion.synthetic import synthetic_dataset, synthetic_inputs
from quantpilot.information.contracts import (
    PermissionState,
    RepostLink,
    SourcePolicy,
    SourceSpec,
    text_hash,
)
from quantpilot.information.store import InformationStore


@pytest.fixture(scope="module")
def data():
    return synthetic_dataset("informative", observations=40, seed=17)


def fold(data):
    samples = data.samples
    return build_fusion_fold(
        data,
        fold_id="validation",
        role="validation",
        train_start=samples[0].base.feature_date,
        evaluation_range=DateRange(samples[25].base.feature_date, samples[34].base.feature_date),
    )


def test_three_groups_share_samples_labels_boundaries_and_original_prices(data):
    part = fold(data)
    batches = tuple(part.batch(mode) for mode in ("price", "information", "fusion"))
    assert batches[0].samples == batches[1].samples == batches[2].samples
    assert len({batch.training_hash for batch in batches}) == 3
    assert all(
        sample.base.label_available_at < batch.fit_cutoff
        for batch in batches
        for sample in batch.samples
    )
    assert all(
        sample.base.label_end <= part.base.evaluation_range.end for sample in part.evaluation
    )
    assert all(row.feature_values[:7] == row.base.feature_values for row in data.samples)
    audit_fusion_fold(data, part)


def test_future_events_sources_and_evaluation_changes_leave_training_stable(data):
    original = fold(data)
    store = data.information.store
    future = store.events[-1]
    future = replace(
        future,
        event_id="future",
        source_record_id="future",
        receipt_sequence=1000,
        received_at=future.received_at.replace(year=2022),
        mappings=tuple(
            replace(m, available_at=m.available_at.replace(year=2022)) for m in future.mappings
        ),
    )
    added = InformationStore(
        store.sources
        + (
            SourceSpec(
                "unused", "Future only", policy=SourcePolicy(training=PermissionState.PENDING)
            ),
        ),
        store.events + (future,),
    )
    extended = build_fusion_dataset(data.information.base, added)
    assert [s.feature_values for s in data.samples] == [s.feature_values for s in extended.samples]
    for mode in ("price", "information", "fusion"):
        assert original.batch(mode).training_hash == fold(extended).batch(mode).training_hash
    cutoff = original.base.training.fit_cutoff
    modified = tuple(
        replace(e, content="SYN_NEG", content_hash=text_hash("SYN_NEG"))
        if e.received_at.date() >= cutoff
        else e
        for e in store.events
    )
    changed = build_fusion_dataset(data.information.base, InformationStore(store.sources, modified))
    changed_fold = fold(changed)
    assert changed.dataset_hash != data.dataset_hash
    for mode in ("price", "information", "fusion"):
        assert original.batch(mode).training_hash == changed_fold.batch(mode).training_hash


def test_actual_training_event_change_affects_information_but_not_price(data):
    store = data.information.store
    first = replace(
        store.events[0], content="SYN_POS SYN_NEG", content_hash=text_hash("SYN_POS SYN_NEG")
    )
    changed = build_fusion_dataset(
        data.information.base, InformationStore(store.sources, (first,) + store.events[1:])
    )
    before, after = fold(data), fold(changed)
    assert before.batch("price").training_hash == after.batch("price").training_hash
    assert before.batch("information").training_hash != after.batch("information").training_hash


def test_unrelated_past_news_is_not_actual_training_input(data):
    store = data.information.store
    unrelated = tuple(
        replace(e, mappings=tuple(replace(m, candidates=("000000.SZ",)) for m in e.mappings))
        for e in store.events
    )
    one = build_fusion_dataset(data.information.base, InformationStore(store.sources, unrelated))
    altered = tuple(
        replace(e, content="SYN_NEG", content_hash=text_hash("SYN_NEG")) for e in unrelated
    )
    two = build_fusion_dataset(data.information.base, InformationStore(store.sources, altered))
    for mode in ("price", "information", "fusion"):
        assert fold(one).batch(mode).training_hash == fold(two).batch(mode).training_hash


def test_future_bait_and_forged_feature_values_are_rejected():
    data = synthetic_dataset("bait", observations=40, seed=17)
    assert data.samples[0].information.active_count == 0
    assert not data.samples[0].event_evidence
    assert all(
        event.received_at <= sample.decision_at
        for sample in data.samples
        for event in sample.event_evidence
    )
    sample = data.samples[0]
    # The next row can see the late bait, but the first row must reject that same evidence.
    with pytest.raises(FusionError, match="future information"):
        replace(sample, event_evidence=data.samples[1].event_evidence)
    forged = replace(
        sample, feature_values=sample.feature_values[:8] + (Decimal(1),) + sample.feature_values[9:]
    )
    with pytest.raises(FusionError, match="reconstruction"):
        audit_fusion_dataset(replace(data, samples=(forged,) + data.samples[1:]))
    with pytest.raises(FusionError, match="decision time"):
        replace(sample, decision_at=sample.decision_at + timedelta(days=1))


@pytest.mark.parametrize(
    "scenario,state",
    [
        ("withdrawal", "withdrawn_count"),
        ("conflict", "conflict_count"),
        ("sparse", "pending_count"),
    ],
)
def test_missing_states_are_retained_not_silently_zero(scenario, state):
    data = synthetic_dataset(scenario, observations=40, seed=17)
    assert any(getattr(row.information, state) > 0 for row in data.samples)
    assert any(row.feature_values[8] is None for row in data.samples)


def test_multi_symbol_common_clock_and_per_symbol_labels():
    data = synthetic_dataset("multi", observations=40, seed=17)
    assert len({row.base.symbol for row in data.samples}) == 2
    assert all(
        event.mappings[0].candidates == (row.base.symbol,)
        for row in data.samples
        for event in row.event_evidence
    )
    assert all(row.decision_at.date() == row.base.feature_date for row in data.samples)


def test_generator_prefix_is_stable():
    short, small_events = synthetic_inputs("informative", observations=40, seed=17)
    long, large_events = synthetic_inputs("informative", observations=50, seed=17)
    assert short[0].data.bars == long[0].data.bars[:40]
    assert small_events.events == large_events.events[:40]


def test_future_repost_relation_cannot_rewrite_training_identity(data):
    store = data.information.store
    linked = replace(
        store.events[1],
        repost=RepostLink("origin", store.events[0].source_record_id, store.events[-1].received_at),
    )
    changed = build_fusion_dataset(
        data.information.base,
        InformationStore(store.sources, (store.events[0], linked) + store.events[2:]),
    )
    for mode in ("price", "information", "fusion"):
        assert fold(data).batch(mode).training_hash == fold(changed).batch(mode).training_hash
    assert data.samples[1].event_evidence == changed.samples[1].event_evidence


@pytest.mark.parametrize("permission", [PermissionState.PENDING, PermissionState.DENIED])
def test_used_repost_ancestry_requires_training_permission(data, permission):
    store = data.information.store
    ancestor = replace(
        store.events[0],
        event_id="ancestor",
        source_id="other",
        source_record_id="ancestor",
        received_at=store.events[0].received_at - timedelta(days=2),
        published_at=None,
        mappings=(),
    )
    linked = replace(
        store.events[0],
        repost=RepostLink("other", "ancestor", store.events[0].received_at),
    )
    events = tuple(
        replace(e, receipt_sequence=i + 1)
        for i, e in enumerate((ancestor, linked) + store.events[1:])
    )
    sources = (
        store.sources[0],
        replace(store.sources[1], policy=SourcePolicy(training=permission)),
    )
    with pytest.raises(FusionError, match="training permission"):
        build_fusion_dataset(data.information.base, InformationStore(sources, events))
