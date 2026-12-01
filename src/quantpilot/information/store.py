"""Immutable in-memory receipt log and causal synthetic information snapshots."""

from dataclasses import dataclass, fields
from datetime import datetime

from quantpilot.information.contracts import (
    EventKind,
    InformationError,
    InformationEvent,
    InformationSnapshot,
    SourceSpec,
    SourceType,
    VisibleEvent,
    utc,
)
from quantpilot.research.contracts import content_hash

RecordKey = tuple[str, str]
MAX_SOURCES = 32
MAX_RECEIPTS = 10000


def _version_hash(event: InformationEvent) -> str:
    """Include every version fact except its transport receipt identity."""
    return content_hash(
        {
            field.name: getattr(event, field.name)
            for field in fields(event)
            if field.name not in ("event_id", "receipt_sequence", "received_at")
        }
    )


@dataclass(frozen=True, slots=True)
class InformationStore:
    """Validated append-only logical log; inputs and nested contracts are immutable."""

    sources: tuple[SourceSpec, ...]
    events: tuple[InformationEvent, ...] = ()

    def __post_init__(self) -> None:
        if type(self.sources) is not tuple or type(self.events) is not tuple:
            raise InformationError("store sources/events require immutable tuples")
        if len(self.sources) > MAX_SOURCES or len(self.events) > MAX_RECEIPTS:
            raise InformationError("synthetic store exceeds source/receipt resource limit")
        sources: dict[str, SourceSpec] = {}
        for source in self.sources:
            if type(source) is not SourceSpec:
                raise InformationError("store requires SourceSpec")
            source.__post_init__()
            if source.source_id in sources:
                raise InformationError("duplicate source identity")
            sources[source.source_id] = source
        event_ids: set[str] = set()
        sequences: set[int] = set()
        versions: dict[tuple[RecordKey, int], InformationEvent] = {}
        latest: dict[RecordKey, InformationEvent] = {}
        first: dict[RecordKey, InformationEvent] = {}
        cursor: tuple[datetime, int] | None = None
        for event in self.events:
            if type(event) is not InformationEvent:
                raise InformationError("store requires InformationEvent")
            event.__post_init__()
            if event.source_id not in sources:
                raise InformationError("event source is not registered")
            source = sources[event.source_id]
            if (source.source_type is SourceType.TRANSCRIPT) != (event.transcript is not None):
                raise InformationError("source type and transcript clock disagree")
            if event.event_id in event_ids or event.receipt_sequence in sequences:
                raise InformationError("receipt identity and sequence must be globally unique")
            if cursor is not None and event.cursor <= cursor:
                raise InformationError("receipts must be strictly ordered by UTC time/sequence")
            cursor = event.cursor
            event_ids.add(event.event_id)
            sequences.add(event.receipt_sequence)
            version_key = (event.key, event.content_version)
            if version_key in versions:
                if _version_hash(event) != _version_hash(versions[version_key]):
                    raise InformationError("duplicate version metadata conflict")
                continue
            previous = latest.get(event.key)
            if previous is None:
                if event.content_version != 1:
                    raise InformationError("record must begin at version one")
                first[event.key] = event
            else:
                if previous.kind is EventKind.WITHDRAWAL:
                    raise InformationError("withdrawn record cannot be revived or revised")
                if event.content_version != previous.content_version + 1:
                    raise InformationError("record versions must be consecutive")
                if event.kind is EventKind.WITHDRAWAL and content_hash(
                    event.mappings
                ) != content_hash(previous.mappings):
                    raise InformationError("withdrawal must retain previous mappings")
            versions[version_key] = event
            latest[event.key] = event
        graph: dict[RecordKey, set[RecordKey]] = {}
        for event in versions.values():
            if event.repost is None:
                continue
            target = event.repost.key
            if target == event.key or target not in first:
                raise InformationError("repost target missing or self-referential")
            if utc(first[target].received_at) > utc(event.repost.known_at):
                raise InformationError("repost target was not received when attribution was known")
            graph.setdefault(event.key, set()).add(target)
        # Iterative traversal avoids recursion failures for legitimate long repost chains.
        completed: set[RecordKey] = set()
        for root in graph:
            stack = [(root, False)]
            active: set[RecordKey] = set()
            while stack:
                node, exiting = stack.pop()
                if exiting:
                    active.remove(node)
                    completed.add(node)
                elif node in active:
                    raise InformationError("cyclic repost attribution")
                elif node not in completed:
                    active.add(node)
                    stack.append((node, True))
                    stack.extend((target, False) for target in graph.get(node, ()))

    @property
    def log_hash(self) -> str:
        """Identity of the whole receipt log, distinct from any historical snapshot."""
        self.__post_init__()
        return content_hash(self)


def append_events(
    store: InformationStore, events: tuple[InformationEvent, ...]
) -> InformationStore:
    """Return a validated new log without backfilling or mutating prior receipts."""
    _validate_store(store)
    if type(events) is not tuple:
        raise InformationError("appended events require immutable tuple")
    return InformationStore(store.sources, store.events + events)


def _validate_store(store: InformationStore) -> None:
    if type(store) is not InformationStore:
        raise InformationError("expected InformationStore")
    store.__post_init__()


def information_as_of(store: InformationStore, at: datetime) -> InformationSnapshot:
    """Expose only first-received latest versions and relationships known by ``at``."""
    _validate_store(store)
    cutoff = utc(at)
    latest: dict[RecordKey, InformationEvent] = {}
    first: dict[RecordKey, datetime] = {}
    seen: set[tuple[RecordKey, int]] = set()
    duplicates = 0
    for event in store.events:
        if utc(event.received_at) > cutoff:
            break
        version_key = (event.key, event.content_version)
        if version_key in seen:
            duplicates += 1
            continue
        seen.add(version_key)
        first.setdefault(event.key, event.received_at)
        latest[event.key] = event
    sources = {source.source_id: source for source in store.sources}
    visible = tuple(
        VisibleEvent(
            event_id=event.event_id,
            source_id=event.source_id,
            source_record_id=event.source_record_id,
            source_type=sources[event.source_id].source_type,
            content_version=event.content_version,
            kind=event.kind,
            content=event.content,
            content_hash=event.content_hash,
            first_received_at=first[event.key],
            received_at=event.received_at,
            published_at=event.published_at,
            first_visible_at=event.first_visible_at,
            revised_at=event.revised_at,
            withdrawn_at=event.withdrawn_at,
            mappings=tuple(m for m in event.mappings if utc(m.available_at) <= cutoff),
            repost=(
                event.repost
                if event.repost is not None and utc(event.repost.known_at) <= cutoff
                else None
            ),
            topic_id=event.topic_id,
            transcript=event.transcript,
        )
        for _, event in sorted(latest.items())
    )
    return InformationSnapshot(at, visible, duplicates)
