"""Unadjusted synthetic daily bars and a receipt-based version log."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import localcontext
from typing import ClassVar, Self

from quantpilot.data.contracts import Adjustment, OHLCVBar, StockSymbol
from quantpilot.governance.contracts import DataClass, GovernanceError, SourceIdentity, aware
from quantpilot.governance.temporal import (
    AvailabilityBasis,
    AvailabilityEvidence,
    PointInTimeSnapshot,
    evaluate_availability,
    validate_snapshot_chain,
)
from quantpilot.indicators.precision import indicator_context
from quantpilot.research.contracts import content_hash

SYNTHETIC_SOURCE_ID = "screener-synthetic-daily"
SYNTHETIC_SOURCE_IDENTITY = SourceIdentity(
    "QuantPilot synthetic fixture author",
    "quantpilot-screener-fixture",
    "synthetic unadjusted daily bars",
    "synthetic",
    "synthetic_fixture",
    "local-generator:quantpilot.screener.synthetic",
    "fixture-v1",
)
AKSHARE_FIXTURE_SOURCE_ID = "screener-synthetic-akshare-format"
_SOURCE_IDENTITIES = {
    SYNTHETIC_SOURCE_ID: SYNTHETIC_SOURCE_IDENTITY.identity_hash,
    AKSHARE_FIXTURE_SOURCE_ID: SourceIdentity(
        "QuantPilot synthetic fixture author",
        "quantpilot-akshare-format-fixture",
        "self-authored unadjusted daily bars in AKShare format",
        "synthetic",
        "synthetic_fixture",
        "local-generator:quantpilot.screener.akshare_fixture",
        "fixture-v1",
    ).identity_hash,
}
_SOURCE_POLICY_VERSION = "1"
_EXCHANGE_TIMEZONE = timezone(timedelta(hours=8))


def exchange_close(day: date) -> datetime:
    """Return the fixture's 15:00 +08:00 close for an explicit economic date."""
    if type(day) is not date:
        raise GovernanceError("screen date must be a date without a time")
    return datetime.combine(day, time(15), _EXCHANGE_TIMEZONE)


def _asset_id(bar: OHLCVBar, source_id: str) -> str:
    prefix = "screener" if source_id == SYNTHETIC_SOURCE_ID else "screener:akshare-format"
    return f"{prefix}:unadjusted-daily:{bar.symbol}:{bar.trade_date}"


def _bar_content_hash(bar: OHLCVBar) -> str:
    # The canonical encoder uses str(Decimal), whose exponent case depends on the context.
    with localcontext(indicator_context()):
        return content_hash(bar)


def _utc_instant(value: datetime, name: str) -> datetime:
    try:
        return aware(value, name)
    except OverflowError as exc:
        raise GovernanceError(f"{name} is outside the supported UTC date range") from exc


@dataclass(frozen=True, slots=True)
class SyntheticBarVersion:
    """One self-authored daily observation bound to its exact M9 snapshot."""

    bar: OHLCVBar
    snapshot: PointInTimeSnapshot
    adjustment: ClassVar[Adjustment] = Adjustment.NONE

    def __post_init__(self) -> None:
        if not isinstance(self.bar, OHLCVBar) or not isinstance(self.snapshot, PointInTimeSnapshot):
            raise GovernanceError("synthetic bar version requires a daily bar and snapshot")
        self.bar.__post_init__()
        self.bar.symbol.__post_init__()
        snapshot = self.snapshot
        snapshot.__post_init__()
        if (
            snapshot.data_class is not DataClass.SYNTHETIC
            or snapshot.source_identity != _SOURCE_IDENTITIES.get(snapshot.source_id)
            or snapshot.policy_version != _SOURCE_POLICY_VERSION
        ):
            raise GovernanceError("bar snapshot must identify the declared synthetic fixture")
        if (
            snapshot.asset_id != _asset_id(self.bar, snapshot.source_id)
            or snapshot.evidence.economic_date != self.bar.trade_date
            or snapshot.content_hash != _bar_content_hash(self.bar)
        ):
            raise GovernanceError("bar snapshot does not bind the supplied observation")
        close = exchange_close(self.bar.trade_date)
        evidence = snapshot.evidence
        for instant in (
            evidence.first_visible_at,
            evidence.published_at,
            evidence.revision_at,
            evidence.received_at,
        ):
            if instant is not None and aware(instant) < close:
                raise GovernanceError("a complete daily bar cannot precede its synthetic close")

    @classmethod
    def create(
        cls,
        bar: OHLCVBar,
        available_at: datetime,
        *,
        previous: SyntheticBarVersion | None = None,
        received_at: datetime | None = None,
        sealed_at: datetime | None = None,
    ) -> Self:
        """Declare a self-authored bar or a later revision with explicit fixture receipt."""
        return cls._create(bar, available_at, SYNTHETIC_SOURCE_ID, previous, received_at, sealed_at)

    @classmethod
    def _create(
        cls,
        bar: OHLCVBar,
        available_at: datetime,
        source_id: str,
        previous: SyntheticBarVersion | None,
        received_at: datetime | None,
        sealed_at: datetime | None,
    ) -> Self:
        if not isinstance(bar, OHLCVBar):
            raise GovernanceError("synthetic version requires a daily bar")
        _utc_instant(available_at, "available_at")
        receipt = available_at if received_at is None else received_at
        seal = available_at if sealed_at is None else sealed_at
        _utc_instant(receipt, "received_at")
        _utc_instant(seal, "sealed_at")
        asset = _asset_id(bar, source_id)
        if previous is not None and (
            not isinstance(previous, SyntheticBarVersion)
            or previous.snapshot.asset_id != asset
            or previous.snapshot.source_id != source_id
        ):
            raise GovernanceError("a bar revision requires a predecessor for the same observation")
        revision = 1 if previous is None else previous.snapshot.revision + 1
        revision_instant = receipt if previous is not None else None
        return cls(
            bar,
            PointInTimeSnapshot(
                asset_id=asset,
                source_id=source_id,
                source_identity=_SOURCE_IDENTITIES[source_id],
                content_hash=_bar_content_hash(bar),
                policy_version=_SOURCE_POLICY_VERSION,
                data_class=DataClass.SYNTHETIC,
                revision=revision,
                supersedes=None if previous is None else previous.snapshot.snapshot_id,
                evidence=AvailabilityEvidence(
                    economic_date=bar.trade_date,
                    published_at=None,
                    first_visible_at=None,
                    received_at=receipt,
                    available_at=available_at,
                    revision_at=revision_instant,
                    revision_known_at=revision_instant,
                    recorded_at=receipt,
                    basis=AvailabilityBasis.SYNTHETIC,
                    evidence_ref=f"synthetic-receipt:{asset}:{revision}",
                ),
                sealed_at=seal,
            ),
        )


@dataclass(frozen=True, slots=True)
class SyntheticPool:
    """Explicit fixed membership and a log ordered by nondecreasing seal time."""

    symbols: tuple[StockSymbol, ...]
    versions: tuple[SyntheticBarVersion, ...]
    source_id: str = SYNTHETIC_SOURCE_ID

    def __post_init__(self) -> None:
        if not isinstance(self.source_id, str) or self.source_id not in _SOURCE_IDENTITIES:
            raise GovernanceError("synthetic pool must identify one declared synthetic fixture")
        if not isinstance(self.symbols, tuple):
            raise GovernanceError("synthetic pool requires a tuple of stock symbols")
        for symbol in self.symbols:
            if not isinstance(symbol, StockSymbol):
                raise GovernanceError("synthetic pool member must be a StockSymbol")
            symbol.__post_init__()
        members = frozenset(self.symbols)
        if len(members) != len(self.symbols):
            raise GovernanceError("synthetic pool membership must be unique")
        if not isinstance(self.versions, tuple):
            raise GovernanceError("synthetic pool requires a tuple of bar versions")
        for version in self.versions:
            if not isinstance(version, SyntheticBarVersion):
                raise GovernanceError("synthetic pool requires explicitly synthetic bar versions")
            version.__post_init__()
            if version.bar.symbol not in members:
                raise GovernanceError("synthetic bar symbol is outside pool membership")
            if version.snapshot.source_id != self.source_id:
                raise GovernanceError("synthetic bar source does not match the pool source")
        snapshots = validate_snapshot_chain(tuple(version.snapshot for version in self.versions))
        if len(snapshots) != len(self.versions):
            # Exact duplicate snapshots are idempotent under the M9 append contract.
            by_revision = {
                (version.snapshot.asset_id, version.snapshot.revision): version
                for version in self.versions
            }
            versions = tuple(
                by_revision[snapshot.asset_id, snapshot.revision] for snapshot in snapshots
            )
            object.__setattr__(self, "versions", versions)

    def known_versions(
        self, screen_date: date, cutoff: datetime
    ) -> tuple[SyntheticBarVersion, ...]:
        """Select one latest sealed and available revision per stock and economic date."""
        close = exchange_close(screen_date)
        instant = _utc_instant(cutoff, "cutoff")
        if instant < close:
            raise GovernanceError("screen cutoff cannot precede the synthetic close")
        return self.visible_versions(screen_date, cutoff)

    def visible_versions(self, through: date, cutoff: datetime) -> tuple[SyntheticBarVersion, ...]:
        """Inspect receipts as of an instant, excluding economic dates beyond the horizon."""
        if type(through) is not date:
            raise GovernanceError("economic horizon must be a date without a time")
        instant = _utc_instant(cutoff, "cutoff")
        known: dict[str, SyntheticBarVersion] = {}
        for version in self.versions:
            snapshot = version.snapshot
            if aware(snapshot.sealed_at) > instant:
                break
            if (
                version.bar.trade_date <= through
                and evaluate_availability(snapshot, instant).allowed
            ):
                known[snapshot.asset_id] = version
        return tuple(known.values())
