"""Small self-authored synthetic timelines, unrelated to real issuers or news."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone

from quantpilot.information.contracts import (
    EventKind,
    InformationError,
    InformationEvent,
    MappingStatus,
    RepostLink,
    SourceSpec,
    SourceType,
    SymbolMapping,
    TranscriptTiming,
    text_hash,
)
from quantpilot.information.store import InformationStore

SCENARIOS = (
    "timeline",
    "delay",
    "crossday",
    "repost",
    "conflict",
    "mapping",
    "transcript",
    "unknown",
    "decision",
)
ZONE = timezone(timedelta(hours=8))


def instant(day: int = 1, hour: int = 14, minute: int = 0) -> datetime:
    """Fixed January 2020 synthetic clock, not today's market information."""
    return datetime(2020, 1, day, hour, minute, tzinfo=ZONE)


def synthetic_event(
    sequence: int,
    record: str,
    received_at: datetime,
    content: str | None = "SYN_POS",
    *,
    source_id: str = "news-a",
    version: int = 1,
) -> InformationEvent:
    return InformationEvent(
        f"synthetic-{sequence}",
        sequence,
        source_id,
        record,
        version,
        received_at,
        content,
        text_hash(content),
        previous_version=version - 1 if version > 1 else None,
        mappings=(SymbolMapping(MappingStatus.EXPLICIT, ("000000.SH",), received_at),),
    )


def synthetic_store(scenario: str = "timeline") -> InformationStore:
    """Build fixtures entirely in memory; all source permission metadata is synthetic N/A."""
    if scenario not in SCENARIOS:
        raise InformationError("unsupported synthetic information scenario")
    sources = (
        SourceSpec("news-a", "Synthetic newsroom A"),
        SourceSpec("news-b", "Synthetic newsroom B"),
        SourceSpec("speech", "Synthetic speech", SourceType.TRANSCRIPT),
    )
    first = replace(
        synthetic_event(1, "record", instant(minute=3)),
        published_at=instant(),
        first_visible_at=instant(),
    )
    events: tuple[InformationEvent, ...]
    if scenario == "timeline":
        revision = replace(
            synthetic_event(2, "record", instant(minute=10), "SYN_NEG", version=2),
            published_at=instant(),
            revised_at=instant(minute=8),
            mappings=first.mappings,
        )
        withdrawal = replace(
            synthetic_event(3, "record", instant(minute=25), None, version=3),
            kind=EventKind.WITHDRAWAL,
            withdrawn_at=instant(minute=20),
            mappings=first.mappings,
        )
        events = (first, revision, withdrawal)
    elif scenario in ("delay", "crossday"):
        arrived = instant(hour=20) if scenario == "delay" else instant(day=2, hour=9)
        events = (
            replace(
                first,
                received_at=arrived,
                mappings=(replace(first.mappings[0], available_at=arrived),),
            ),
        )
    elif scenario == "repost":
        duplicate = replace(
            first, event_id="synthetic-2", receipt_sequence=2, received_at=instant(minute=4)
        )
        repost = replace(
            synthetic_event(3, "copy", instant(minute=5), source_id="news-b"),
            repost=RepostLink("news-a", "record", instant(minute=8)),
        )
        events = (first, duplicate, repost)
    elif scenario == "conflict":
        events = (
            replace(first, topic_id="synthetic-topic"),
            replace(
                synthetic_event(2, "opposite", instant(minute=4), "SYN_NEG", source_id="news-b"),
                topic_id="synthetic-topic",
            ),
        )
    elif scenario == "mapping":
        events = (
            replace(
                first,
                mappings=(
                    first.mappings[0],
                    SymbolMapping(MappingStatus.EXPLICIT, ("000000.SZ",), instant(minute=6)),
                ),
            ),
            replace(
                synthetic_event(2, "ambiguous", instant(minute=4)),
                mappings=(
                    SymbolMapping(
                        MappingStatus.AMBIGUOUS, ("000000.SH", "000000.SZ"), instant(minute=4)
                    ),
                ),
            ),
        )
    elif scenario == "transcript":
        timing = TranscriptTiming(
            instant(hour=9),
            instant(hour=9, minute=2),
            instant(hour=9, minute=3),
            instant(hour=9, minute=5),
        )
        original = replace(
            synthetic_event(1, "segment", instant(hour=9, minute=7), source_id="speech"),
            transcript=timing,
        )
        correction = replace(
            synthetic_event(
                2, "segment", instant(hour=9, minute=12), "SYN_NEG", source_id="speech", version=2
            ),
            transcript=replace(timing, transcribed_at=instant(hour=9, minute=10)),
            revised_at=instant(hour=9, minute=10),
            mappings=original.mappings,
        )
        events = (original, correction)
    elif scenario == "unknown":
        events = (
            synthetic_event(1, "empty", instant(), ""),
            synthetic_event(2, "pending", instant(minute=1), None),
            synthetic_event(3, "unknown", instant(minute=2), "synthetic unclassified text"),
        )
    else:
        original = synthetic_event(1, "signal", instant(hour=15))
        revision = replace(
            synthetic_event(2, "signal", instant(day=3, hour=17), "SYN_NEG", version=2),
            revised_at=instant(day=3, hour=16, minute=30),
            mappings=original.mappings,
        )
        events = (original, revision)
    return InformationStore(sources, events)
