"""Windowed, as-of synthetic information features with explicit evidence."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal, localcontext

from quantpilot.indicators.precision import indicator_context
from quantpilot.information.contracts import (
    SYNTHETIC_SYMBOLS,
    EventKind,
    InformationError,
    InformationSnapshot,
    MappingStatus,
    VisibleEvent,
    utc,
)
from quantpilot.information.sentiment import RULE_VERSION, SentimentStatus, score_text


@dataclass(frozen=True, slots=True)
class InformationFeatures:
    symbol: str
    as_of: datetime
    window_seconds: Decimal
    active_count: int
    positive_count: int
    negative_count: int
    neutral_count: int
    unknown_count: int
    pending_count: int
    withdrawn_count: int
    revision_count: int
    ambiguous_count: int
    conflict_count: int
    possible_duplicate_count: int
    net_score: Decimal | None
    snapshot_hash: str
    used_event_ids: tuple[str, ...]
    source_count: int
    scored_count: int
    rule_version: str = RULE_VERSION


def _root(event: VisibleEvent, events: dict[tuple[str, str], VisibleEvent]) -> tuple[str, str]:
    seen: set[tuple[str, str]] = set()
    while event.repost is not None:
        if event.key in seen:
            raise InformationError("cyclic visible repost relation")
        seen.add(event.key)
        target = events.get(event.repost.key)
        if target is None:
            raise InformationError("visible repost target missing")
        if utc(target.first_received_at) > utc(event.repost.known_at):
            raise InformationError("repost origin unavailable when relationship was known")
        event = target
    return event.key


def aggregate_information(
    snapshot: InformationSnapshot,
    symbol: str,
    window: timedelta = timedelta(days=1),
) -> InformationFeatures:
    """Aggregate latest visible versions anchored to each record's first receipt.

    Counts describe representative events after explicit repost folding. Revisions,
    withdrawals and ambiguous mappings count underlying window records. Duplicate
    count is the number of active representatives sharing exact nonempty text;
    those uncertain duplicates remain in the score. used_event_ids includes all
    relevant records, including folded reposts, withdrawals and ambiguous records.
    """
    if not isinstance(snapshot, InformationSnapshot):
        raise InformationError("aggregate requires InformationSnapshot")
    snapshot.__post_init__()
    if type(symbol) is not str or symbol not in SYNTHETIC_SYMBOLS:
        raise InformationError("symbol must belong to synthetic master")
    if type(window) is not timedelta or not timedelta(0) < window <= timedelta(days=36500):
        raise InformationError("window requires positive bounded timedelta")
    at = utc(snapshot.as_of)
    start = at - window
    by_key = {event.key: event for event in snapshot.events}
    roots = {event.key: _root(event, by_key) for event in snapshot.events}
    relevant: list[VisibleEvent] = []
    explicit: list[VisibleEvent] = []
    ambiguous = 0
    for event in snapshot.events:
        if not start < utc(event.first_received_at) <= at:
            continue
        matches = [mapping for mapping in event.mappings if symbol in mapping.candidates]
        if not matches:
            continue
        relevant.append(event)
        if any(mapping.status is not MappingStatus.EXPLICIT for mapping in matches):
            ambiguous += 1
        else:
            explicit.append(event)
    withdrawn = [event for event in explicit if event.kind is EventKind.WITHDRAWAL]
    active = [event for event in explicit if event.kind is not EventKind.WITHDRAWAL]
    groups: dict[tuple[str, str], list[VisibleEvent]] = {}
    for event in active:
        groups.setdefault(roots[event.key], []).append(event)
    representatives = [
        min(
            group,
            key=lambda event: (
                event.key != root,
                utc(event.first_received_at),
                event.key,
                event.event_id,
            ),
        )
        for root, group in sorted(groups.items())
    ]
    sentiments = {event.key: score_text(event.content) for event in representatives}
    topics: dict[str, list[VisibleEvent]] = {}
    for event in representatives:
        if event.topic_id is not None:
            topics.setdefault(event.topic_id, []).append(event)
    conflicts: set[tuple[str, str]] = set()
    for topic_events in topics.values():
        positive_sources = {
            event.source_id
            for event in topic_events
            if sentiments[event.key].status is SentimentStatus.POSITIVE
        }
        negative_sources = {
            event.source_id
            for event in topic_events
            if sentiments[event.key].status is SentimentStatus.NEGATIVE
        }
        for event in topic_events:
            status = sentiments[event.key].status
            opposite = (
                negative_sources
                if status is SentimentStatus.POSITIVE
                else positive_sources
                if status is SentimentStatus.NEGATIVE
                else set()
            )
            if opposite - {event.source_id}:
                conflicts.add(event.key)
    hashes: dict[str, int] = {}
    for event in representatives:
        if event.content and event.content_hash is not None:
            hashes[event.content_hash] = hashes.get(event.content_hash, 0) + 1
    scores = [
        result.score
        for key, result in sentiments.items()
        if key not in conflicts and result.score is not None
    ]
    with localcontext(indicator_context()):
        window_seconds = Decimal(window.days * 86400 + window.seconds) + Decimal(
            window.microseconds
        ) / Decimal(1000000)
        net_score = sum(scores, Decimal(0)) / Decimal(len(scores)) if scores else None
    counts = {
        status: sum(result.status is status for result in sentiments.values())
        for status in SentimentStatus
    }
    return InformationFeatures(
        symbol=symbol,
        as_of=snapshot.as_of,
        window_seconds=window_seconds,
        active_count=len(representatives),
        positive_count=counts[SentimentStatus.POSITIVE],
        negative_count=counts[SentimentStatus.NEGATIVE],
        neutral_count=counts[SentimentStatus.NEUTRAL],
        unknown_count=counts[SentimentStatus.UNKNOWN],
        pending_count=counts[SentimentStatus.PENDING],
        withdrawn_count=len(withdrawn),
        revision_count=sum(event.content_version > 1 for event in relevant),
        ambiguous_count=ambiguous,
        conflict_count=len(conflicts),
        possible_duplicate_count=sum(count for count in hashes.values() if count > 1),
        net_score=net_score,
        snapshot_hash=snapshot.snapshot_hash,
        used_event_ids=tuple(sorted(event.event_id for event in relevant)),
        source_count=len({event.source_id for event in active}),
        scored_count=len(scores),
    )
