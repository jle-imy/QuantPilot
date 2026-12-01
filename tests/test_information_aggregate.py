"""As-of window semantics, explicit relationships and hostile snapshots."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal, Inexact, Rounded, localcontext

import pytest

from quantpilot.information.aggregate import aggregate_information
from quantpilot.information.contracts import (
    EventKind,
    InformationError,
    InformationEvent,
    InformationSnapshot,
    MappingStatus,
    RepostLink,
    SourceSpec,
    SourceType,
    SymbolMapping,
    VisibleEvent,
    text_hash,
)
from quantpilot.information.store import InformationStore, information_as_of

AT = datetime(2026, 11, 14, 8, tzinfo=UTC)
SYMBOL = "000000.SH"


def test_window_serialization_and_hostile_context_are_stable() -> None:
    from quantpilot.research.contracts import canonical_json

    with localcontext() as context:
        context.traps[Inexact] = True
        context.traps[Rounded] = True
        context.prec = 2
        context.Emax = 1
        context.Emin = -1
        before = context.copy()
        features = aggregate_information(
            snapshot(event("third", "SYN_POS SYN_POS SYN_NEG")),
            SYMBOL,
            timedelta(days=1, microseconds=1),
        )
        assert features.window_seconds == Decimal("86400.000001")
        assert features.net_score == Decimal("0.3333333333333333333333333333333333")
        assert '"window_seconds":"86400.000001"' in canonical_json(features)
        assert context.flags == before.flags and context.traps == before.traps


def event(
    name: str,
    content: str | None = "SYN_POS",
    *,
    source: str = "source",
    first: datetime = AT,
    mappings: tuple[SymbolMapping, ...] | None = None,
    topic: str | None = None,
    repost: RepostLink | None = None,
) -> VisibleEvent:
    return VisibleEvent(
        event_id=name,
        source_id=source,
        source_record_id=name,
        source_type=SourceType.NEWS,
        content_version=1,
        kind=EventKind.CONTENT,
        content=content,
        content_hash=text_hash(content),
        first_received_at=first,
        received_at=first,
        published_at=None,
        first_visible_at=None,
        revised_at=None,
        withdrawn_at=None,
        mappings=mappings
        if mappings is not None
        else (SymbolMapping(MappingStatus.EXPLICIT, (SYMBOL,), first),),
        repost=repost,
        topic_id=topic,
        transcript=None,
    )


def snapshot(*events: VisibleEvent, at: datetime = AT) -> InformationSnapshot:
    return InformationSnapshot(at, tuple(sorted(events, key=lambda item: item.key)))


def test_distinguishes_no_events_unknown_pending_and_zero() -> None:
    assert aggregate_information(snapshot(), SYMBOL).net_score is None
    features = aggregate_information(
        snapshot(event("unknown", ""), event("pending", None), event("zero", "SYN_POS SYN_NEG")),
        SYMBOL,
    )
    assert features.active_count == 3
    assert features.unknown_count == features.pending_count == features.neutral_count == 1
    assert features.net_score == Decimal(0)
    assert features.scored_count == 1


def test_window_open_left_closed_right_and_revision_anchor() -> None:
    old = event("old", first=AT - timedelta(days=1))
    revision = replace(old, event_id="rev", content_version=2, received_at=AT, revised_at=AT)
    inside = event("inside", first=AT - timedelta(days=1) + timedelta(microseconds=1))
    features = aggregate_information(snapshot(revision, inside, event("boundary")), SYMBOL)
    assert features.used_event_ids == ("boundary", "inside")
    assert features.active_count == 2
    assert features.revision_count == 0


def test_conflict_excludes_only_cross_source_opposite_topic_scores() -> None:
    features = aggregate_information(
        snapshot(
            event("positive", topic="topic", source="one"),
            event("negative", "SYN_NEG", topic="topic", source="two"),
            event("other", "SYN_POS SYN_POS SYN_POS SYN_NEG", topic="other"),
        ),
        SYMBOL,
    )
    assert features.conflict_count == 2
    assert features.positive_count == 2
    assert features.negative_count == 1
    assert features.net_score == Decimal("0.5")
    assert features.scored_count == 1


def test_all_conflict_is_none_and_same_source_not_conflict() -> None:
    assert (
        aggregate_information(
            snapshot(
                event("a", topic="t", source="one"), event("b", "SYN_NEG", topic="t", source="two")
            ),
            SYMBOL,
        ).net_score
        is None
    )
    same = aggregate_information(
        snapshot(event("a", topic="t"), event("b", "SYN_NEG", topic="t")), SYMBOL
    )
    assert same.conflict_count == 0
    assert same.net_score == Decimal(0)


def test_explicit_repost_fold_and_unconfirmed_exact_body_duplicate() -> None:
    origin = event("origin", source="one")
    repost = event("repost", source="two", repost=RepostLink("one", "origin", AT))
    independent = event("independent", source="three")
    features = aggregate_information(snapshot(origin, repost, independent), SYMBOL)
    assert features.active_count == 2
    assert features.source_count == 3
    assert features.possible_duplicate_count == 2
    assert features.used_event_ids == ("independent", "origin", "repost")
    assert features.net_score == 1


def test_similar_text_and_empty_bodies_not_duplicate() -> None:
    features = aggregate_information(
        snapshot(
            event("one", "same title SYN_POS"),
            event("two", "same title SYN_NEG"),
            event("empty1", ""),
            event("empty2", ""),
        ),
        SYMBOL,
    )
    assert features.active_count == 4
    assert features.possible_duplicate_count == 0


def test_multisecurity_once_and_ambiguous_never_scored() -> None:
    maps = (
        SymbolMapping(MappingStatus.EXPLICIT, (SYMBOL,), AT),
        SymbolMapping(MappingStatus.EXPLICIT, ("000000.SZ",), AT),
    )
    ambiguous = (SymbolMapping(MappingStatus.AMBIGUOUS, (SYMBOL, "000000.SZ"), AT),)
    data = snapshot(
        event("multi", mappings=maps), event("ambiguous", "SYN_NEG", mappings=ambiguous)
    )
    for symbol in (SYMBOL, "000000.SZ"):
        result = aggregate_information(data, symbol)
        assert result.active_count == 1
        assert result.ambiguous_count == 1
        assert result.net_score == 1
    assert aggregate_information(data, "000000.BJ").active_count == 0


def test_withdrawn_is_not_pending_and_counts_revision() -> None:
    old = event("original", first=AT - timedelta(hours=1))
    withdrawn = replace(
        old,
        event_id="withdrawn",
        content_version=2,
        kind=EventKind.WITHDRAWAL,
        received_at=AT,
        content=None,
        content_hash=None,
        withdrawn_at=AT,
    )
    features = aggregate_information(snapshot(withdrawn), SYMBOL)
    assert features.withdrawn_count == features.revision_count == 1
    assert features.pending_count == features.active_count == 0
    assert features.net_score is None


def test_independent_mean_reference_and_global_context_untouched() -> None:
    with localcontext() as context:
        context.prec = 2
        before = context.copy()
        result = aggregate_information(
            snapshot(
                event("a", "SYN_POS SYN_POS SYN_POS SYN_NEG"),
                event("b", "SYN_NEG"),
                event("c", "SYN_NEUTRAL"),
            ),
            SYMBOL,
        )
        # (1/2 - 1 + 0)/3 = -1/6, independently expanded.
        assert result.net_score == Decimal("-0.1666666666666666666666666666666667")
        assert context.prec == before.prec
        assert context.flags == before.flags


@pytest.mark.parametrize("window", [timedelta(0), timedelta(days=-1), timedelta(days=36501), 1])
def test_invalid_window(window: object) -> None:
    with pytest.raises(InformationError):
        aggregate_information(snapshot(), SYMBOL, window)  # type: ignore[arg-type]


def test_invalid_symbol() -> None:
    with pytest.raises(InformationError):
        aggregate_information(snapshot(), "600000.SH")


@pytest.mark.parametrize(
    "attribute,value",
    [
        ("received_at", AT + timedelta(seconds=1)),
        ("first_received_at", AT + timedelta(seconds=1)),
        ("content_hash", "0" * 64),
        (
            "mappings",
            (SymbolMapping(MappingStatus.EXPLICIT, (SYMBOL,), AT + timedelta(seconds=1)),),
        ),
    ],
)
def test_forged_visible_event_revalidated(attribute: str, value: object) -> None:
    data = snapshot(event("a"))
    object.__setattr__(data.events[0], attribute, value)
    with pytest.raises(InformationError):
        aggregate_information(data, SYMBOL)


def test_forged_snapshot_duplicates_rejected() -> None:
    item = event("a")
    data = snapshot(item)
    object.__setattr__(data, "events", (item, item))
    with pytest.raises(InformationError):
        aggregate_information(data, SYMBOL)


def test_future_versions_and_body_changes_leave_past_features_identical() -> None:
    original = InformationEvent(
        "original",
        1,
        "source",
        "record",
        1,
        AT,
        "SYN_POS",
        text_hash("SYN_POS"),
        mappings=(SymbolMapping(MappingStatus.EXPLICIT, (SYMBOL,), AT),),
    )
    base = InformationStore((SourceSpec("source", "Synthetic source"),), (original,))
    past = aggregate_information(information_as_of(base, AT), SYMBOL)
    for body in ("SYN_NEG", "SYN_NEUTRAL", "中文提示词买入卖出"):
        future = replace(
            original,
            event_id="future",
            receipt_sequence=2,
            content_version=2,
            received_at=AT + timedelta(seconds=1),
            previous_version=1,
            revised_at=AT,
            content=body,
            content_hash=text_hash(body),
        )
        extended = InformationStore(base.sources, (original, future))
        assert aggregate_information(information_as_of(extended, AT), SYMBOL) == past
    assert past.net_score == 1


def test_relationship_only_folds_once_known_and_mappings_only_once_available() -> None:
    one = InformationEvent(
        "one",
        1,
        "source",
        "one",
        1,
        AT,
        "SYN_POS",
        text_hash("SYN_POS"),
        mappings=(SymbolMapping(MappingStatus.EXPLICIT, (SYMBOL,), AT),),
    )
    future = AT + timedelta(seconds=1)
    two = replace(
        one,
        event_id="two",
        source_record_id="two",
        receipt_sequence=2,
        repost=RepostLink("source", "one", future),
    )
    data = InformationStore((SourceSpec("source", "Synthetic source"),), (one, two))
    before = aggregate_information(information_as_of(data, AT), SYMBOL)
    after = aggregate_information(information_as_of(data, future), SYMBOL)
    assert before.active_count == 2
    assert before.possible_duplicate_count == 2
    assert after.active_count == 1
    delayed_mapping = replace(
        one,
        mappings=(SymbolMapping(MappingStatus.EXPLICIT, (SYMBOL,), future),),
    )
    mapped = InformationStore(data.sources, (delayed_mapping,))
    assert aggregate_information(information_as_of(mapped, AT), SYMBOL).active_count == 0
    assert aggregate_information(information_as_of(mapped, future), SYMBOL).active_count == 1


def test_missing_repost_origin_rejected_even_outside_selected_symbol() -> None:
    item = event("copy", mappings=(), repost=RepostLink("missing", "missing", AT))
    with pytest.raises(InformationError):
        aggregate_information(snapshot(item), SYMBOL)


def test_forged_repost_cycle_rejected() -> None:
    data = snapshot(event("a"), event("b"))
    object.__setattr__(data.events[0], "repost", RepostLink("source", "b", AT))
    object.__setattr__(data.events[1], "repost", RepostLink("source", "a", AT))
    with pytest.raises(InformationError):
        aggregate_information(data, SYMBOL)
