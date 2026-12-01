"""Frozen synthetic information identities, permission metadata and visible state."""

import hashlib
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from enum import StrEnum

from quantpilot.errors import DataValidationError
from quantpilot.research.contracts import content_hash

INFORMATION_DISCLAIMER = "Synthetic Information Only — Not Real News Evidence"
SCHEMA = "information-events-v1"
SYNTHETIC_SYMBOLS = ("000000.SH", "000000.SZ", "000000.BJ")


class InformationError(DataValidationError):
    """Invalid information identity, provenance, time, version or bounded input."""


def identifier(value: str, name: str) -> None:
    if type(value) is not str or re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", value) is None:
        raise InformationError(f"{name} requires 1..64 ASCII identity characters")


def text_value(value: str, name: str, limit: int = 8192) -> None:
    if type(value) is not str or len(value) > limit:
        raise InformationError(f"{name} must be text of at most {limit} characters")
    try:
        value.encode("utf-8", errors="strict")
    except UnicodeError as exc:
        raise InformationError(f"{name} is not valid UTF-8 text") from exc


def utc(value: datetime) -> datetime:
    """Compare instants in UTC while retaining the original timestamp in the contract."""
    if type(value) is not datetime or value.tzinfo is None or value.utcoffset() is None:
        raise InformationError("timestamp must have an explicit timezone")
    if not 1900 <= value.year <= 2200:
        raise InformationError("timestamp outside supported 1900..2200 range")
    converted = value.astimezone(UTC)
    restored = converted.astimezone(value.tzinfo)
    if (
        restored.replace(tzinfo=None) != value.replace(tzinfo=None)
        or restored.utcoffset() != value.utcoffset()
    ):
        raise InformationError("nonexistent local timestamp")
    return converted


def text_hash(content: str | None) -> str | None:
    if content is None:
        return None
    text_value(content, "content")
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


class PermissionState(StrEnum):
    VERIFIED = "verified"
    PENDING = "pending"
    NOT_APPLICABLE = "not_applicable"
    DENIED = "denied"


class SourceType(StrEnum):
    NEWS = "news"
    TRANSCRIPT = "transcript"


class EventKind(StrEnum):
    CONTENT = "content"
    WITHDRAWAL = "withdrawal"


class MappingStatus(StrEnum):
    EXPLICIT = "explicit"
    AMBIGUOUS = "ambiguous"
    UNKNOWN = "unknown"
    CONFLICT = "conflict"


@dataclass(frozen=True, slots=True)
class SourcePolicy:
    storage: PermissionState = PermissionState.NOT_APPLICABLE
    training: PermissionState = PermissionState.NOT_APPLICABLE
    redistribution: PermissionState = PermissionState.NOT_APPLICABLE
    retention_days: int | None = None
    evidence: str = "self-authored synthetic fixture; no third-party rights assertion"
    checked_on: date | None = None

    def __post_init__(self) -> None:
        for state in (self.storage, self.training, self.redistribution):
            if not isinstance(state, PermissionState):
                raise InformationError("permission state requires explicit enum")
        text_value(self.evidence, "permission evidence", 2048)
        if self.checked_on is not None and type(self.checked_on) is not date:
            raise InformationError("permission check date requires date")
        if self.retention_days is not None and (
            type(self.retention_days) is not int or not 1 <= self.retention_days <= 36500
        ):
            raise InformationError("retention days require 1..36500 or unknown")
        if PermissionState.VERIFIED in (self.storage, self.training, self.redistribution):
            if not self.evidence or self.checked_on is None:
                raise InformationError("verified permission requires dated evidence")


@dataclass(frozen=True, slots=True)
class SourceSpec:
    source_id: str
    name: str
    source_type: SourceType = SourceType.NEWS
    policy: SourcePolicy = SourcePolicy()
    access_method: str = "synthetic_fixture"
    is_synthetic: bool = True

    def __post_init__(self) -> None:
        identifier(self.source_id, "source_id")
        text_value(self.name, "source name", 256)
        if not self.name or not isinstance(self.source_type, SourceType):
            raise InformationError("source requires name and type")
        if not isinstance(self.policy, SourcePolicy):
            raise InformationError("source requires policy metadata")
        self.policy.__post_init__()
        if self.is_synthetic is not True or self.access_method != "synthetic_fixture":
            raise InformationError("M7 accepts synthetic fixtures only; external access disabled")
        if self.policy.storage is PermissionState.DENIED:
            raise InformationError("denied source cannot be ingested")


@dataclass(frozen=True, slots=True)
class SymbolMapping:
    status: MappingStatus
    candidates: tuple[str, ...]
    available_at: datetime
    evidence: str = "explicit synthetic identifier"
    rule_version: str = "synthetic-symbol-map-v1"

    def __post_init__(self) -> None:
        utc(self.available_at)
        if not isinstance(self.status, MappingStatus) or not isinstance(self.candidates, tuple):
            raise InformationError("mapping requires explicit status and tuple candidates")
        if any(type(s) is not str or s not in SYNTHETIC_SYMBOLS for s in self.candidates) or len(
            set(self.candidates)
        ) != len(self.candidates):
            raise InformationError("mapping candidates must be unique synthetic master symbols")
        if self.status is MappingStatus.EXPLICIT and len(self.candidates) != 1:
            raise InformationError("explicit mapping requires exactly one symbol")
        if self.status is MappingStatus.AMBIGUOUS and len(self.candidates) < 2:
            raise InformationError("ambiguous mapping requires multiple candidates")
        text_value(self.evidence, "mapping evidence", 1024)
        if not self.evidence or self.rule_version != "synthetic-symbol-map-v1":
            raise InformationError("mapping evidence/version missing")


@dataclass(frozen=True, slots=True)
class RepostLink:
    source_id: str
    source_record_id: str
    known_at: datetime
    evidence: str = "explicit synthetic repost attribution"

    def __post_init__(self) -> None:
        identifier(self.source_id, "origin source")
        identifier(self.source_record_id, "origin record")
        utc(self.known_at)
        text_value(self.evidence, "repost evidence", 1024)
        if not self.evidence:
            raise InformationError("repost requires evidence")

    @property
    def key(self) -> tuple[str, str]:
        return self.source_id, self.source_record_id


@dataclass(frozen=True, slots=True)
class TranscriptTiming:
    started_at: datetime
    uttered_at: datetime
    segment_end_at: datetime
    transcribed_at: datetime

    def __post_init__(self) -> None:
        times = tuple(
            map(utc, (self.started_at, self.uttered_at, self.segment_end_at, self.transcribed_at))
        )
        if tuple(sorted(times)) != times:
            raise InformationError("transcript timestamps are reversed")


@dataclass(frozen=True, slots=True)
class InformationEvent:
    event_id: str
    receipt_sequence: int
    source_id: str
    source_record_id: str
    content_version: int
    received_at: datetime
    content: str | None
    content_hash: str | None
    kind: EventKind = EventKind.CONTENT
    previous_version: int | None = None
    published_at: datetime | None = None
    first_visible_at: datetime | None = None
    revised_at: datetime | None = None
    withdrawn_at: datetime | None = None
    language: str = "synthetic"
    mappings: tuple[SymbolMapping, ...] = ()
    repost: RepostLink | None = None
    topic_id: str | None = None
    transcript: TranscriptTiming | None = None
    is_synthetic: bool = True
    provenance: str = "self-authored synthetic event"
    schema_version: str = SCHEMA

    def __post_init__(self) -> None:
        for name in ("event_id", "source_id", "source_record_id"):
            identifier(getattr(self, name), name)
        if type(self.receipt_sequence) is not int or not 1 <= self.receipt_sequence <= 10**9:
            raise InformationError("receipt_sequence requires positive bounded integer")
        if type(self.content_version) is not int or not 1 <= self.content_version <= 1000:
            raise InformationError("content_version requires integer in 1..1000")
        if self.previous_version != (
            self.content_version - 1 if self.content_version > 1 else None
        ):
            raise InformationError("previous_version must reference immediate version")
        if self.previous_version is not None and type(self.previous_version) is not int:
            raise InformationError("previous_version requires integer")
        received = utc(self.received_at)
        for name in ("published_at", "first_visible_at", "revised_at", "withdrawn_at"):
            timestamp = getattr(self, name)
            if timestamp is not None and utc(timestamp) > received:
                raise InformationError(f"{name} cannot follow system receipt")
        if not isinstance(self.kind, EventKind):
            raise InformationError("kind requires EventKind")
        if self.content_hash != text_hash(self.content):
            raise InformationError("content hash mismatch")
        if self.kind is EventKind.WITHDRAWAL:
            if self.content_version == 1 or self.withdrawn_at is None or self.content is not None:
                raise InformationError("withdrawal requires prior version, known time, no body")
        elif self.withdrawn_at is not None:
            raise InformationError("content event cannot carry withdrawal time")
        if self.content_version == 1 and self.revised_at is not None:
            raise InformationError("original version cannot have revision time")
        if not isinstance(self.mappings, tuple) or len(self.mappings) > 4:
            raise InformationError("mappings require bounded tuple")
        for mapping in self.mappings:
            if not isinstance(mapping, SymbolMapping):
                raise InformationError("invalid mapping")
            mapping.__post_init__()
        if self.repost is not None:
            if not isinstance(self.repost, RepostLink):
                raise InformationError("invalid repost link")
            self.repost.__post_init__()
        if self.transcript is not None:
            if not isinstance(self.transcript, TranscriptTiming):
                raise InformationError("invalid transcript clock")
            self.transcript.__post_init__()
            if utc(self.transcript.transcribed_at) > received:
                raise InformationError("transcript not complete when received")
        if self.topic_id is not None:
            identifier(self.topic_id, "topic_id")
        text_value(self.language, "language", 32)
        text_value(self.provenance, "provenance", 1024)
        if (
            not self.language
            or not self.provenance
            or self.is_synthetic is not True
            or self.schema_version != SCHEMA
        ):
            raise InformationError("synthetic event provenance/schema required")

    @property
    def key(self) -> tuple[str, str]:
        return self.source_id, self.source_record_id

    @property
    def cursor(self) -> tuple[datetime, int]:
        return utc(self.received_at), self.receipt_sequence


@dataclass(frozen=True, slots=True)
class VisibleEvent:
    event_id: str
    source_id: str
    source_record_id: str
    source_type: SourceType
    content_version: int
    kind: EventKind
    content: str | None
    content_hash: str | None
    first_received_at: datetime
    received_at: datetime
    published_at: datetime | None
    first_visible_at: datetime | None
    revised_at: datetime | None
    withdrawn_at: datetime | None
    mappings: tuple[SymbolMapping, ...]
    repost: RepostLink | None
    topic_id: str | None
    transcript: TranscriptTiming | None

    def __post_init__(self) -> None:
        if not isinstance(self.source_type, SourceType):
            raise InformationError("visible source type requires explicit enum")
        if type(self.content_version) is not int or not 1 <= self.content_version <= 1000:
            raise InformationError("visible version requires integer in 1..1000")
        if utc(self.first_received_at) > utc(self.received_at):
            raise InformationError("first receipt cannot follow current receipt")
        InformationEvent(
            event_id=self.event_id,
            receipt_sequence=1,
            source_id=self.source_id,
            source_record_id=self.source_record_id,
            content_version=self.content_version,
            received_at=self.received_at,
            content=self.content,
            content_hash=self.content_hash,
            kind=self.kind,
            previous_version=self.content_version - 1 if self.content_version > 1 else None,
            published_at=self.published_at,
            first_visible_at=self.first_visible_at,
            revised_at=self.revised_at,
            withdrawn_at=self.withdrawn_at,
            mappings=self.mappings,
            repost=self.repost,
            topic_id=self.topic_id,
            transcript=self.transcript,
        )
        if (self.source_type is SourceType.TRANSCRIPT) != (self.transcript is not None):
            raise InformationError("transcript source/clock mismatch")

    @property
    def key(self) -> tuple[str, str]:
        return self.source_id, self.source_record_id


@dataclass(frozen=True, slots=True)
class InformationSnapshot:
    as_of: datetime
    events: tuple[VisibleEvent, ...]
    duplicates_ignored: int = 0
    schema_version: str = SCHEMA

    def __post_init__(self) -> None:
        at = utc(self.as_of)
        if (
            self.schema_version != SCHEMA
            or not isinstance(self.events, tuple)
            or len(self.events) > 10000
        ):
            raise InformationError("invalid snapshot schema/events")
        if type(self.duplicates_ignored) is not int or self.duplicates_ignored < 0:
            raise InformationError("invalid duplicate count")
        keys: set[tuple[str, str]] = set()
        ids: set[str] = set()
        for event in self.events:
            if not isinstance(event, VisibleEvent):
                raise InformationError("snapshot requires visible events")
            event.__post_init__()
            if event.key in keys or event.event_id in ids:
                raise InformationError("duplicate snapshot identity")
            keys.add(event.key)
            ids.add(event.event_id)
            if utc(event.received_at) > at:
                raise InformationError("future event in snapshot")
            if any(utc(mapping.available_at) > at for mapping in event.mappings):
                raise InformationError("future mapping in snapshot")
            if event.repost is not None and utc(event.repost.known_at) > at:
                raise InformationError("future repost relation in snapshot")

    @property
    def snapshot_hash(self) -> str:
        self.__post_init__()
        return content_hash((self.schema_version, self.as_of, self.events))
