"""Versioned in-memory source evidence, with independent rights for each use.

Records describe reviewed evidence; they do not authenticate a rights holder or
provide a real acquisition/execution channel. No URL in a record is fetched.
"""

from dataclasses import dataclass
from datetime import datetime

from quantpilot.governance.contracts import (
    AssetRecord,
    DataClass,
    Decision,
    GovernanceError,
    IntendedUse,
    Outcome,
    PermissionStatus,
    SourceIdentity,
    aware,
    digest_field,
    text_field,
)


def _window(start: datetime, end: datetime | None) -> None:
    if end is not None and aware(end, "valid_until") <= aware(start, "valid_from"):
        raise GovernanceError("valid_until must be later than valid_from")
    aware(start, "valid_from")


def _active(start: datetime, end: datetime | None, at: datetime) -> bool:
    return aware(start) <= at and (end is None or at < aware(end))


def _texts(values: tuple[str, ...], name: str) -> None:
    if not isinstance(values, tuple) or len(values) > 256:
        raise GovernanceError(f"invalid {name} tuple")
    for value in values:
        text_field(value, name)
    if len(set(values)) != len(values):
        raise GovernanceError(f"duplicate {name}")


@dataclass(frozen=True, slots=True)
class TermsEvidence:
    """A reviewed reference bound to identity, rights holder, policy and scope."""

    evidence_id: str
    source_identity: str
    policy_version: str
    evidence_type: str
    rights_holder: str
    reference: str
    statement: str
    observed_at: datetime
    valid_from: datetime
    valid_until: datetime | None = None
    intended_uses: tuple[IntendedUse, ...] = ()

    def __post_init__(self) -> None:
        for name in ("evidence_id", "policy_version", "rights_holder", "reference", "statement"):
            text_field(getattr(self, name), name)
        digest_field(self.source_identity, "source_identity")
        if self.evidence_type not in ("identity", "terms", "synthetic_authorship"):
            raise GovernanceError("unknown evidence_type")
        aware(self.observed_at, "observed_at")
        _window(self.valid_from, self.valid_until)
        if (
            not isinstance(self.intended_uses, tuple)
            or any(not isinstance(use, IntendedUse) for use in self.intended_uses)
            or len(set(self.intended_uses)) != len(self.intended_uses)
        ):
            raise GovernanceError("invalid evidence intended_uses")
        if self.evidence_type == "terms" and not self.intended_uses:
            raise GovernanceError("terms evidence requires specific intended_uses")


@dataclass(frozen=True, slots=True)
class UsePermission:
    """One use, without inferring rights to any adjacent operation."""

    intended_use: IntendedUse
    status: PermissionStatus
    evidence_ids: tuple[str, ...]
    valid_from: datetime
    valid_until: datetime | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.intended_use, IntendedUse):
            raise GovernanceError("invalid intended_use")
        if not isinstance(self.status, PermissionStatus):
            raise GovernanceError("invalid permission status")
        _texts(self.evidence_ids, "permission evidence_ids")
        if not self.evidence_ids:
            raise GovernanceError("permission requires evidence references")
        _window(self.valid_from, self.valid_until)


@dataclass(frozen=True, slots=True)
class DataSourceRecord:
    """An immutable policy revision; uncertain evidence remains representable."""

    source_id: str
    identity: SourceIdentity
    data_class: DataClass
    policy_version: str
    effective_at: datetime
    evidence: tuple[TermsEvidence, ...]
    permissions: tuple[UsePermission, ...]
    official_documentation: tuple[str, ...] = ()
    restrictions: tuple[str, ...] = ()
    notes: str = "Evidence declarations require independent review."
    current_status: str = "active"
    derived_permissions: tuple[UsePermission, ...] = ()

    def __post_init__(self) -> None:
        text_field(self.source_id, "source_id")
        text_field(self.policy_version, "policy_version")
        text_field(self.notes, "notes")
        if not isinstance(self.identity, SourceIdentity) or not isinstance(
            self.data_class, DataClass
        ):
            raise GovernanceError("invalid source identity or classification")
        self.identity.__post_init__()
        if self.current_status not in ("active", "suspended", "review"):
            raise GovernanceError("invalid source current_status")
        aware(self.effective_at, "effective_at")
        if (
            not isinstance(self.evidence, tuple)
            or len(self.evidence) > 256
            or any(not isinstance(item, TermsEvidence) for item in self.evidence)
        ):
            raise GovernanceError("invalid source evidence")
        for item in self.evidence:
            item.__post_init__()
        if len({item.evidence_id for item in self.evidence}) != len(self.evidence):
            raise GovernanceError("duplicate source evidence id")
        if (
            not isinstance(self.permissions, tuple)
            or len(self.permissions) > 256
            or any(not isinstance(item, UsePermission) for item in self.permissions)
        ):
            raise GovernanceError("invalid source permissions")
        for permission in self.permissions:
            permission.__post_init__()
        if not isinstance(self.derived_permissions, tuple) or len(self.derived_permissions) > 256:
            raise GovernanceError("invalid derived permissions")
        for permission in self.derived_permissions:
            if not isinstance(permission, UsePermission):
                raise GovernanceError("invalid derived permission")
            permission.__post_init__()
        _texts(self.official_documentation, "official_documentation")
        _texts(self.restrictions, "restrictions")


class SourceRegistry:
    """Append-only policy history kept in memory, never saved implicitly."""

    def __init__(self, records: tuple[DataSourceRecord, ...] = ()) -> None:
        if not isinstance(records, tuple) or len(records) > 4096:
            raise GovernanceError("invalid registry records")
        self._records: tuple[DataSourceRecord, ...] = ()
        for record in records:
            self.register(record)

    @property
    def records(self) -> tuple[DataSourceRecord, ...]:
        """Retain every accepted revision for audit."""
        return self._records

    def register(self, record: DataSourceRecord) -> None:
        """Reject duplicate revisions and ambiguous effective instants."""
        if not isinstance(record, DataSourceRecord):
            raise GovernanceError("registry requires DataSourceRecord")
        record.__post_init__()
        if len(self._records) >= 4096:
            raise GovernanceError("registry capacity exceeded")
        for previous in self._records:
            if not isinstance(previous, DataSourceRecord):
                raise GovernanceError("invalid registry record")
            previous.__post_init__()
            if previous.source_id == record.source_id and (
                previous.policy_version == record.policy_version
                or aware(previous.effective_at) == aware(record.effective_at)
            ):
                raise GovernanceError("duplicate or conflicting source policy revision")
        self._records += (record,)

    def get_current(self, source_id: str, as_of: datetime) -> DataSourceRecord | None:
        """Select the latest policy effective at the explicitly requested time."""
        text_field(source_id, "source_id")
        at = aware(as_of, "as_of")
        for record in self._records:
            if not isinstance(record, DataSourceRecord):
                raise GovernanceError("invalid registry record")
            record.__post_init__()
        candidates = [
            record
            for record in self._records
            if record.source_id == source_id and aware(record.effective_at) <= at
        ]
        return max(candidates, key=lambda record: aware(record.effective_at), default=None)


def _valid_evidence(record: DataSourceRecord, evidence: TermsEvidence, at: datetime) -> bool:
    return (
        evidence.source_identity == record.identity.identity_hash
        and evidence.policy_version == record.policy_version
        and evidence.rights_holder == record.identity.authority
        and aware(evidence.observed_at) <= at
        and _active(evidence.valid_from, evidence.valid_until, at)
    )


def evaluate_source_access(
    registry: SourceRegistry,
    asset: AssetRecord,
    intended_use: IntendedUse,
    as_of: datetime,
    *,
    derived: bool = False,
) -> Decision:
    """Fail closed on unknown identity, missing rights, expiry and policy drift."""
    if not isinstance(registry, SourceRegistry) or not isinstance(asset, AssetRecord):
        raise GovernanceError("invalid registry or asset")
    if not isinstance(intended_use, IntendedUse):
        raise GovernanceError("invalid intended_use")
    asset.__post_init__()
    at = aware(as_of, "as_of")
    record = registry.get_current(asset.source_id, at)
    if record is None:
        return Decision(Outcome.NEEDS_REVIEW, ("source_not_registered_at_time",))
    if record.policy_version != asset.policy_version:
        return Decision(Outcome.NEEDS_REVIEW, ("source_policy_changed",))
    if record.identity.identity_hash != asset.source_identity:
        return Decision(Outcome.DENY, ("source_identity_mismatch",))
    if record.data_class != asset.data_class:
        return Decision(Outcome.DENY, ("source_classification_mismatch",))
    if record.current_status != "active":
        return Decision(Outcome.NEEDS_REVIEW, ("source_status_requires_review",))
    if record.data_class in (DataClass.UNKNOWN, DataClass.REAL_UNVERIFIED):
        return Decision(Outcome.NEEDS_REVIEW, ("source_identity_unverified",))
    evidence = {item.evidence_id: item for item in record.evidence}
    required_kind = "identity"
    if record.data_class is DataClass.SYNTHETIC:
        if (
            record.identity.source_type != "synthetic"
            or record.identity.acquisition_method != "synthetic_fixture"
        ):
            return Decision(Outcome.DENY, ("synthetic_origin_mismatch",))
        required_kind = "synthetic_authorship"
    elif (
        record.identity.source_type == "synthetic"
        or record.identity.acquisition_method == "synthetic_fixture"
    ):
        return Decision(Outcome.DENY, ("real_classification_synthetic_origin",))
    identity_ids = tuple(
        item.evidence_id
        for item in record.evidence
        if item.evidence_type == required_kind and _valid_evidence(record, item, at)
    )
    if not identity_ids:
        return Decision(Outcome.NEEDS_REVIEW, ("identity_evidence_missing_or_invalid",))
    if type(derived) is not bool:
        raise GovernanceError("derived scope must be explicit bool")
    scoped = record.derived_permissions if derived else record.permissions
    permissions = [item for item in scoped if item.intended_use is intended_use]
    active = [item for item in permissions if _active(item.valid_from, item.valid_until, at)]
    if not active:
        return Decision(
            Outcome.NEEDS_REVIEW, ("use_permission_missing_or_outside_window",), identity_ids
        )
    if len({item.status for item in active}) != 1:
        return Decision(Outcome.NEEDS_REVIEW, ("conflicting_use_permissions",), identity_ids)
    terms_ids: list[str] = []
    for permission in active:
        for evidence_id in permission.evidence_ids:
            item = evidence.get(evidence_id)
            if (
                item is None
                or item.evidence_type != "terms"
                or intended_use not in item.intended_uses
                or (derived and IntendedUse.DERIVED not in item.intended_uses)
                or not _valid_evidence(record, item, at)
            ):
                return Decision(
                    Outcome.NEEDS_REVIEW, ("use_evidence_missing_or_invalid",), identity_ids
                )
            terms_ids.append(evidence_id)
    ids = tuple(dict.fromkeys((*identity_ids, *terms_ids)))
    status = active[0].status
    if status is PermissionStatus.VERIFIED_DENIED:
        return Decision(Outcome.DENY, ("use_explicitly_denied",), ids)
    if status is not PermissionStatus.VERIFIED_PERMITTED:
        return Decision(Outcome.NEEDS_REVIEW, (f"use_permission_{status.value}",), ids)
    return Decision(Outcome.ALLOW, ("source_and_use_evidence_matched",), ids)
