"""Independent causal examples and hostile boundary cases for the receipt log."""

from dataclasses import FrozenInstanceError, replace
from datetime import UTC, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from quantpilot.information.contracts import (
    EventKind,
    InformationError,
    InformationEvent,
    MappingStatus,
    PermissionState,
    RepostLink,
    SourcePolicy,
    SourceSpec,
    SourceType,
    SymbolMapping,
    TranscriptTiming,
    text_hash,
)
from quantpilot.information.store import InformationStore, append_events, information_as_of

BASE = datetime(2026, 1, 2, 14, tzinfo=timezone(timedelta(hours=8)))
SOURCES = (SourceSpec("news", "Synthetic news"), SourceSpec("other", "Synthetic other"))


def moment(minutes: int) -> datetime:
    return BASE + timedelta(minutes=minutes)


def event(sequence: int = 1, minute: int = 3, **changes: object) -> InformationEvent:
    values: dict[str, object] = {
        "event_id": f"e{sequence}",
        "receipt_sequence": sequence,
        "source_id": "news",
        "source_record_id": "record",
        "content_version": 1,
        "received_at": moment(minute),
        "content": "SYN_POS",
        "content_hash": text_hash("SYN_POS"),
        "published_at": moment(0),
    }
    values.update(changes)
    return InformationEvent(**values)  # type: ignore[arg-type]


def mapping(minute: int = 3) -> SymbolMapping:
    return SymbolMapping(MappingStatus.EXPLICIT, ("000000.SH",), moment(minute))


def test_revision_withdrawal_receipt_boundaries_and_old_object() -> None:
    original = event(mappings=(mapping(),))
    revision = event(
        2,
        10,
        content_version=2,
        previous_version=1,
        content="SYN_NEG",
        content_hash=text_hash("SYN_NEG"),
        revised_at=moment(8),
        mappings=original.mappings,
    )
    withdrawal = event(
        3,
        25,
        content_version=3,
        previous_version=2,
        kind=EventKind.WITHDRAWAL,
        content=None,
        content_hash=None,
        withdrawn_at=moment(20),
        mappings=original.mappings,
    )
    old = InformationStore(SOURCES, (original,))
    store = append_events(old, (revision, withdrawal))
    assert old.events == (original,)
    assert information_as_of(store, moment(1)).events == ()
    for minute in (3, 5, 9):
        assert information_as_of(store, moment(minute)).events[0].content == "SYN_POS"
    for minute in (10, 11, 22):
        assert information_as_of(store, moment(minute)).events[0].content == "SYN_NEG"
    current = information_as_of(store, moment(25)).events[0]
    assert current.kind is EventKind.WITHDRAWAL
    assert current.mappings == original.mappings
    assert current.first_received_at == moment(3)
    assert current.received_at == moment(25)


def test_duplicate_receipt_has_no_snapshot_identity_or_first_receipt_effect() -> None:
    original = event()
    old = InformationStore(SOURCES, (original,))
    duplicate = replace(original, event_id="repeat", receipt_sequence=2, received_at=moment(6))
    store = append_events(old, (duplicate,))
    before = information_as_of(old, moment(7))
    after = information_as_of(store, moment(7))
    assert after.events == before.events
    assert after.snapshot_hash == before.snapshot_hash
    assert after.duplicates_ignored == 1
    assert store.log_hash != old.log_hash


@pytest.mark.parametrize(
    "changes",
    [
        {"published_at": None},
        {"language": "changed"},
        {"topic_id": "changed"},
        {"mappings": (mapping(5),)},
        {"provenance": "changed"},
        {"content": "other", "content_hash": text_hash("other")},
    ],
)
def test_duplicate_must_preserve_every_version_fact(changes: dict[str, object]) -> None:
    original = event()
    duplicate = replace(original, event_id="repeat", receipt_sequence=2, received_at=moment(6))
    duplicate = replace(duplicate, **changes)
    with pytest.raises(InformationError, match="metadata conflict"):
        InformationStore(SOURCES, (original, duplicate))


def test_future_append_and_future_metadata_perturbation_preserve_past() -> None:
    original = event(mappings=(mapping(15),), repost=RepostLink("other", "origin", moment(16)))
    origin = event(2, 5, source_id="other", source_record_id="origin")
    store = InformationStore(SOURCES, (original, origin))
    past = information_as_of(store, moment(10))
    assert past.events[0].mappings == ()
    assert past.events[0].repost is None
    modified = replace(original, mappings=(mapping(20),), repost=None)
    future = event(
        3, 40, source_record_id="future", content="future", content_hash=text_hash("future")
    )
    changed = InformationStore(SOURCES, (modified, origin, future))
    assert information_as_of(changed, moment(10)).snapshot_hash == past.snapshot_hash
    later = information_as_of(store, moment(16))
    assert later.events[0].mappings == original.mappings
    assert later.events[0].repost == original.repost


@pytest.mark.parametrize("case", ["jump", "unknown", "revive", "withdraw_mapping"])
def test_invalid_version_chains(case: str) -> None:
    original = event(mappings=(mapping(),))
    withdrawal = event(
        2,
        5,
        content_version=2,
        previous_version=1,
        kind=EventKind.WITHDRAWAL,
        content=None,
        content_hash=None,
        withdrawn_at=moment(4),
        mappings=original.mappings,
    )
    if case == "jump":
        receipts = (original, event(2, 5, content_version=3, previous_version=2))
    elif case == "unknown":
        receipts = (event(1, 3, content_version=2, previous_version=1),)
    elif case == "revive":
        receipts = (original, withdrawal, event(3, 7, content_version=3, previous_version=2))
    else:
        receipts = (original, replace(withdrawal, mappings=()))
    with pytest.raises(InformationError):
        InformationStore(SOURCES, receipts)


@pytest.mark.parametrize("case", ["self", "missing", "too_early", "cycle"])
def test_repost_references_reject_impossible_history(case: str) -> None:
    first = event()
    if case == "self":
        receipts = (replace(first, repost=RepostLink("news", "record", moment(3))),)
    elif case == "missing":
        receipts = (replace(first, repost=RepostLink("other", "missing", moment(10))),)
    elif case == "too_early":
        receipts = (
            replace(first, repost=RepostLink("other", "origin", moment(4))),
            event(2, 5, source_id="other", source_record_id="origin"),
        )
    else:
        receipts = (
            replace(first, repost=RepostLink("other", "origin", moment(10))),
            event(
                2,
                5,
                source_id="other",
                source_record_id="origin",
                repost=RepostLink("news", "record", moment(10)),
            ),
        )
    with pytest.raises(InformationError):
        InformationStore(SOURCES, receipts)


def test_utc_equal_instants_and_sequence_order() -> None:
    first = event()
    same_instant = first.received_at.astimezone(UTC)
    second = event(2, source_record_id="second", received_at=same_instant)
    store = InformationStore(SOURCES, (first, second))
    assert len(information_as_of(store, same_instant).events) == 2
    with pytest.raises(InformationError, match="ordered"):
        InformationStore(SOURCES, (second, first))
    with pytest.raises(InformationError):
        append_events(store, (event(3, 2, source_record_id="late_backfill"),))


def test_dst_fold_order_uses_utc_and_nonexistent_time_rejected() -> None:
    zone = ZoneInfo("America/New_York")
    first_time = datetime(2026, 11, 1, 1, 30, tzinfo=zone, fold=0)
    second_time = datetime(2026, 11, 1, 1, 15, tzinfo=zone, fold=1)
    first = event(received_at=first_time, published_at=None)
    second = event(2, source_record_id="second", received_at=second_time, published_at=None)
    store = InformationStore(SOURCES, (first, second))
    assert len(information_as_of(store, first_time).events) == 1
    assert len(information_as_of(store, second_time).events) == 2
    with pytest.raises(InformationError, match="nonexistent"):
        event(received_at=datetime(2026, 3, 8, 2, 30, tzinfo=zone), published_at=None)


@pytest.mark.parametrize("case", ["ids", "sequence", "source", "sources", "list", "bad_type"])
def test_identity_and_collection_boundaries(case: str) -> None:
    first = event()
    with pytest.raises(InformationError):
        if case == "ids":
            InformationStore(SOURCES, (first, event(2, 5, event_id=first.event_id)))
        elif case == "sequence":
            InformationStore(SOURCES, (first, event(1, 5, event_id="different")))
        elif case == "source":
            InformationStore(SOURCES, (replace(first, source_id="unregistered"),))
        elif case == "sources":
            InformationStore((SOURCES[0], SOURCES[0]))
        elif case == "list":
            InformationStore(SOURCES, [first])  # type: ignore[arg-type]
        else:
            InformationStore(SOURCES, (object(),))  # type: ignore[arg-type]


def test_revalidates_tampered_frozen_graph_at_every_public_boundary() -> None:
    first = event(mappings=(mapping(),))
    store = InformationStore(SOURCES, (first,))
    with pytest.raises(FrozenInstanceError):
        store.events = ()  # type: ignore[misc]
    object.__setattr__(first.mappings[0], "evidence", "")
    for operation in (
        lambda: InformationStore(store.sources, store.events),
        lambda: append_events(store, ()),
        lambda: information_as_of(store, moment(5)),
        lambda: store.log_hash,
    ):
        with pytest.raises(InformationError):
            operation()


def test_source_policy_and_synthetic_boundary_are_rechecked() -> None:
    source = SourceSpec("news", "Synthetic")
    store = InformationStore((source,), (event(),))
    object.__setattr__(source, "is_synthetic", False)
    with pytest.raises(InformationError):
        information_as_of(store, moment(5))
    with pytest.raises(InformationError):
        SourceSpec("denied", "Synthetic", policy=SourcePolicy(storage=PermissionState.DENIED))


def test_transcript_source_clock_and_corrected_versions() -> None:
    source = SourceSpec("news", "Synthetic transcript", SourceType.TRANSCRIPT)
    timing = TranscriptTiming(moment(-10), moment(-8), moment(-7), moment(2))
    first = event(transcript=timing)
    correction = event(
        2,
        8,
        content_version=2,
        previous_version=1,
        revised_at=moment(6),
        transcript=replace(timing, transcribed_at=moment(7)),
        content="SYN_NEG",
        content_hash=text_hash("SYN_NEG"),
    )
    store = InformationStore((source,), (first, correction))
    assert information_as_of(store, moment(1)).events == ()
    assert information_as_of(store, moment(7)).events[0].content == "SYN_POS"
    assert information_as_of(store, moment(8)).events[0].content == "SYN_NEG"
    with pytest.raises(InformationError):
        InformationStore(SOURCES, (first,))
    with pytest.raises(InformationError):
        InformationStore((source,), (event(),))
    with pytest.raises(InformationError):
        event(transcript=replace(timing, transcribed_at=moment(4)))


@pytest.mark.parametrize(
    "changes",
    [
        {"received_at": datetime(2026, 1, 2)},
        {"published_at": moment(4)},
        {"content_hash": "wrong"},
        {"receipt_sequence": True},
        {"previous_version": True},
        {"content": "\ud800", "content_hash": "wrong"},
    ],
)
def test_invalid_time_encoding_hash_and_types_rejected(changes: dict[str, object]) -> None:
    with pytest.raises(InformationError):
        event(**changes)


def test_pending_and_empty_body_are_distinct() -> None:
    pending = event(content=None, content_hash=None)
    empty = event(2, 5, source_record_id="empty", content="", content_hash=text_hash(""))
    visible = information_as_of(InformationStore(SOURCES, (pending, empty)), moment(5))
    bodies = {item.source_record_id: item.content for item in visible.events}
    assert bodies == {"record": None, "empty": ""}


def test_store_resource_limits_and_empty_store() -> None:
    assert information_as_of(InformationStore(()), moment(5)).events == ()
    with pytest.raises(InformationError, match="resource limit"):
        InformationStore((SOURCES[0],) * 33)
    with pytest.raises(InformationError, match="resource limit"):
        InformationStore(SOURCES, (event(),) * 10001)
