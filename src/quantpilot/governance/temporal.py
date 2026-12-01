"""Receipt-based immutable snapshots; publication never proves historical receipt."""

from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum

from quantpilot.governance.contracts import (
    VERSION,
    DataClass,
    Decision,
    GovernanceError,
    Outcome,
    aware,
    digest_field,
    text_field,
)
from quantpilot.research.contracts import content_hash


class AvailabilityBasis(StrEnum):
    RECEIPT = "receipt"
    IMPORT = "import"
    SYNTHETIC = "synthetic_fixture"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class AvailabilityEvidence:
    economic_date: date | None
    published_at: datetime | None
    first_visible_at: datetime | None
    received_at: datetime
    available_at: datetime
    revision_at: datetime | None
    revision_known_at: datetime | None
    recorded_at: datetime
    basis: AvailabilityBasis
    evidence_ref: str

    def __post_init__(self) -> None:
        if self.economic_date is not None and type(self.economic_date) is not date:
            raise GovernanceError("economic_date must be a date")
        if not isinstance(self.basis, AvailabilityBasis):
            raise GovernanceError("availability basis must be explicit")
        text_field(self.evidence_ref, "evidence_ref")
        received = aware(self.received_at, "received_at")
        available = aware(self.available_at, "available_at")
        recorded = aware(self.recorded_at, "recorded_at")
        if available < received or recorded < received:
            raise GovernanceError("availability and receipt recording must follow receipt")
        for name in ("published_at", "first_visible_at", "revision_at"):
            value = getattr(self, name)
            if value is not None and aware(value, name) > received:
                raise GovernanceError(f"{name} cannot follow receipt")
        if (self.revision_at is None) != (self.revision_known_at is None):
            raise GovernanceError("revision source and knowledge times must be paired")
        if self.revision_known_at is not None:
            known = aware(self.revision_known_at, "revision_known_at")
            if not received <= known <= available:
                raise GovernanceError("revision knowledge must follow receipt before availability")
        if self.basis is AvailabilityBasis.IMPORT and received != recorded:
            raise GovernanceError("historical import cannot assert earlier system receipt")
        if self.basis is AvailabilityBasis.RECEIPT and received != recorded:
            raise GovernanceError("receipt evidence must be recorded at actual receipt")


@dataclass(frozen=True, slots=True)
class PointInTimeSnapshot:
    asset_id: str
    source_id: str
    source_identity: str
    content_hash: str
    policy_version: str
    data_class: DataClass
    revision: int
    supersedes: str | None
    evidence: AvailabilityEvidence
    sealed_at: datetime
    schema_version: str = VERSION

    def __post_init__(self) -> None:
        for name in ("asset_id", "source_id", "policy_version"):
            text_field(getattr(self, name), name)
        for name in ("source_identity", "content_hash"):
            digest_field(getattr(self, name), name)
        if not isinstance(self.data_class, DataClass) or self.schema_version != VERSION:
            raise GovernanceError("invalid snapshot classification or schema")
        if type(self.revision) is not int or not 1 <= self.revision <= 10000:
            raise GovernanceError("snapshot revision must be 1..10000")
        if self.supersedes is not None:
            digest_field(self.supersedes, "supersedes")
        if (self.revision == 1) != (self.supersedes is None):
            raise GovernanceError("revision must explicitly name its predecessor")
        if not isinstance(self.evidence, AvailabilityEvidence):
            raise GovernanceError("snapshot requires availability evidence")
        self.evidence.__post_init__()
        if (self.data_class is DataClass.SYNTHETIC) != (
            self.evidence.basis is AvailabilityBasis.SYNTHETIC
        ):
            raise GovernanceError("synthetic basis and asset classification must match")
        if (self.revision == 1) != (self.evidence.revision_at is None):
            raise GovernanceError("revision evidence must match snapshot revision")
        if aware(self.sealed_at, "sealed_at") < max(
            aware(self.evidence.recorded_at), aware(self.evidence.available_at)
        ):
            raise GovernanceError("snapshot cannot be sealed before recording or availability")

    @property
    def snapshot_id(self) -> str:
        """Bind only this revision's evidence, never the future revision log."""
        return content_hash(self)


def validate_snapshot_chain(
    snapshots: tuple[PointInTimeSnapshot, ...],
) -> tuple[PointInTimeSnapshot, ...]:
    """Validate append order and unbranched histories; exact repeated snapshots are idempotent."""
    if not isinstance(snapshots, tuple) or len(snapshots) > 10000:
        raise GovernanceError("snapshot history must be a bounded tuple")
    for snapshot in snapshots:
        if not isinstance(snapshot, PointInTimeSnapshot):
            raise GovernanceError("invalid snapshot history member")
        snapshot.__post_init__()
    ordered: list[PointInTimeSnapshot] = []
    previous: dict[str, PointInTimeSnapshot] = {}
    identities: set[str] = set()
    last_sealed: datetime | None = None
    for snapshot in snapshots:
        if snapshot.snapshot_id in identities:
            continue
        sealed = aware(snapshot.sealed_at)
        if last_sealed is not None and sealed < last_sealed:
            raise GovernanceError("snapshot append order cannot backfill sealed history")
        last_sealed = sealed
        identities.add(snapshot.snapshot_id)
        prior = previous.get(snapshot.asset_id)
        if prior is None:
            if snapshot.revision != 1:
                raise GovernanceError("snapshot chain must begin with revision one")
        else:
            if snapshot.revision != prior.revision + 1 or snapshot.supersedes != prior.snapshot_id:
                raise GovernanceError("broken, cyclic or branched snapshot chain")
            if (snapshot.source_id, snapshot.source_identity, snapshot.data_class) != (
                prior.source_id,
                prior.source_identity,
                prior.data_class,
            ):
                raise GovernanceError("revision changed asset source identity")
            if snapshot.content_hash == prior.content_hash:
                raise GovernanceError("repeated content is not a new revision")
            if snapshot.evidence.economic_date != prior.evidence.economic_date:
                raise GovernanceError("revision changed economic date")
            for name in ("received_at", "available_at", "recorded_at"):
                if aware(getattr(snapshot.evidence, name)) <= aware(getattr(prior.evidence, name)):
                    raise GovernanceError(
                        "revision cannot backfill an earlier receipt or availability"
                    )
            if aware(snapshot.sealed_at) < aware(prior.sealed_at):
                raise GovernanceError("revision seal cannot move backwards")
        previous[snapshot.asset_id] = snapshot
        ordered.append(snapshot)
    return tuple(ordered)


def evaluate_availability(snapshot: PointInTimeSnapshot, at: datetime) -> Decision:
    """Use actual system receipt/availability, independently of source publication."""
    snapshot.__post_init__()
    instant = aware(at, "at")
    evidence = snapshot.evidence
    refs = (evidence.evidence_ref,)
    if instant < max(aware(evidence.available_at), aware(evidence.recorded_at)):
        return Decision(Outcome.DENY, ("not_yet_available",), refs)
    if evidence.basis is AvailabilityBasis.UNKNOWN:
        return Decision(Outcome.NEEDS_REVIEW, ("availability_basis_unknown",), refs)
    if (
        evidence.basis is AvailabilityBasis.SYNTHETIC
        and snapshot.data_class is not DataClass.SYNTHETIC
    ):
        return Decision(Outcome.DENY, ("synthetic_basis_real_asset",), refs)
    return Decision(Outcome.ALLOW, ("receipt_available",), refs)


def snapshot_as_of(
    snapshots: tuple[PointInTimeSnapshot, ...], asset_id: str, at: datetime
) -> PointInTimeSnapshot | None:
    """Return the latest known revision without future evidence in its identity."""
    text_field(asset_id, "asset_id")
    instant = aware(at, "at")
    selected = None
    for snapshot in validate_snapshot_chain(snapshots):
        if (
            snapshot.asset_id == asset_id
            and max(aware(snapshot.evidence.available_at), aware(snapshot.evidence.recorded_at))
            <= instant
        ):
            selected = snapshot
    return selected
