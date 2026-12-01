"""Shared v1 identities and decisions. Hashes are not external authentication."""

from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from re import fullmatch

from quantpilot.errors import DataValidationError
from quantpilot.research.contracts import content_hash

VERSION = "governance-v1"


class GovernanceError(DataValidationError):
    """Malformed, conflicting or inadmissible governance input."""


class DataClass(StrEnum):
    SYNTHETIC = "synthetic"
    REAL_VERIFIED = "real_verified"
    REAL_UNVERIFIED = "real_unverified"
    UNKNOWN = "unknown"


class IntendedUse(StrEnum):
    ACCESS = "access"
    DOWNLOAD = "download"
    CACHE = "cache"
    RETAIN = "retain"
    RESEARCH = "research"
    TRAIN = "train"
    DERIVED = "derived"
    DISPLAY = "display"
    REDISTRIBUTE = "redistribute"
    COMMERCIAL = "commercial"


class PermissionStatus(StrEnum):
    VERIFIED_PERMITTED = "verified_permitted"
    VERIFIED_DENIED = "verified_denied"
    UNVERIFIED = "unverified"
    NEEDS_REVIEW = "needs_review"
    EXPIRED = "expired"


class Outcome(StrEnum):
    ALLOW = "allow"
    DENY = "deny"
    NEEDS_REVIEW = "needs_review"


def text_field(value: str, name: str, *, limit: int = 2048) -> None:
    """Reject blank, unbounded, control-containing and invalid Unicode metadata."""
    if (
        not isinstance(value, str)
        or not value.strip()
        or value.strip() != value
        or len(value) > limit
        or any(ord(c) < 32 for c in value)
    ):
        raise GovernanceError(f"invalid {name}")
    try:
        value.encode("utf-8")
    except UnicodeError as exc:
        raise GovernanceError(f"invalid Unicode in {name}") from exc


def digest_field(value: str, name: str) -> None:
    """Require a canonical SHA-256 content identity."""
    if not isinstance(value, str) or fullmatch(r"[0-9a-f]{64}", value) is None:
        raise GovernanceError(f"invalid {name} digest")


def aware(value: datetime, name: str = "time") -> datetime:
    """Validate explicit timezone and reject nonexistent local timestamps."""
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise GovernanceError(f"{name} must have an explicit timezone")
    utc = value.astimezone(UTC)
    if utc.astimezone(value.tzinfo).replace(tzinfo=None) != value.replace(tzinfo=None):
        raise GovernanceError(f"{name} is a nonexistent local time")
    return utc


@dataclass(frozen=True, slots=True)
class Decision:
    outcome: Outcome
    reasons: tuple[str, ...]
    evidence_ids: tuple[str, ...] = ()
    policy_version: str = VERSION

    def __post_init__(self) -> None:
        if not isinstance(self.outcome, Outcome) or not isinstance(self.reasons, tuple):
            raise GovernanceError("invalid decision")
        if not self.reasons:
            raise GovernanceError("decision requires machine-readable reasons")
        for reason in self.reasons:
            text_field(reason, "reason")
        if not isinstance(self.evidence_ids, tuple):
            raise GovernanceError("evidence_ids must be a tuple")
        for evidence in self.evidence_ids:
            text_field(evidence, "evidence_id")
        text_field(self.policy_version, "policy_version")

    @property
    def allowed(self) -> bool:
        """Review and denied decisions both fail closed."""
        return self.outcome is Outcome.ALLOW


def combine_decisions(*decisions: Decision) -> Decision:
    """Keep every reason; a denial dominates a pending review."""
    if not decisions:
        return Decision(Outcome.DENY, ("missing_checks",))
    outcome = Outcome.ALLOW
    if any(d.outcome is Outcome.DENY for d in decisions):
        outcome = Outcome.DENY
    elif any(d.outcome is Outcome.NEEDS_REVIEW for d in decisions):
        outcome = Outcome.NEEDS_REVIEW
    return Decision(
        outcome,
        tuple(dict.fromkeys(r for d in decisions for r in d.reasons)),
        tuple(dict.fromkeys(e for d in decisions for e in d.evidence_ids)),
    )


@dataclass(frozen=True, slots=True)
class SourceIdentity:
    authority: str
    provider_name: str
    dataset_name: str
    source_type: str
    acquisition_method: str
    endpoint_identity: str
    source_version: str

    def __post_init__(self) -> None:
        for name in self.__dataclass_fields__:
            text_field(getattr(self, name), name)

    @property
    def identity_hash(self) -> str:
        """Bind all identity fields, not just a URL or source display name."""
        return content_hash(self)


@dataclass(frozen=True, slots=True)
class AssetRecord:
    asset_id: str
    source_id: str
    source_identity: str
    policy_version: str
    data_class: DataClass
    content_hash: str
    snapshot_id: str
    acquired_at: datetime
    retention_policy_id: str

    def __post_init__(self) -> None:
        for name in ("asset_id", "source_id", "policy_version", "retention_policy_id"):
            text_field(getattr(self, name), name)
        for name in ("source_identity", "content_hash", "snapshot_id"):
            digest_field(getattr(self, name), name)
        if not isinstance(self.data_class, DataClass):
            raise GovernanceError("data_class must be explicit")
        aware(self.acquired_at, "acquired_at")
