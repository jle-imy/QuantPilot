"""Explicit composition of independent rights, retention and historical-time gates."""

from dataclasses import dataclass
from datetime import datetime

from quantpilot.governance.contracts import (
    AssetRecord,
    Decision,
    GovernanceError,
    IntendedUse,
    Outcome,
    aware,
    combine_decisions,
)
from quantpilot.governance.retention import RetentionPolicy, evaluate_retention
from quantpilot.governance.sources import SourceRegistry, evaluate_source_access
from quantpilot.governance.temporal import (
    PointInTimeSnapshot,
    evaluate_availability,
    snapshot_as_of,
    validate_snapshot_chain,
)


@dataclass(frozen=True, slots=True)
class GovernanceContext:
    registry: SourceRegistry
    assets: tuple[AssetRecord, ...]
    snapshots: tuple[PointInTimeSnapshot, ...]
    retention: tuple[RetentionPolicy, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.registry, SourceRegistry):
            raise GovernanceError("registry required")
        if (
            not isinstance(self.assets, tuple)
            or not isinstance(self.retention, tuple)
            or len(self.assets) > 10000
            or len(self.retention) > 4096
        ):
            raise GovernanceError("assets and retention must be tuples")
        for asset in self.assets:
            if not isinstance(asset, AssetRecord):
                raise GovernanceError("invalid asset")
            asset.__post_init__()
        if len({a.asset_id for a in self.assets}) != len(self.assets):
            raise GovernanceError("duplicate asset_id")
        validate_snapshot_chain(self.snapshots)
        for policy in self.retention:
            if not isinstance(policy, RetentionPolicy):
                raise GovernanceError("invalid retention policy")
            policy.__post_init__()
        if len({p.policy_id for p in self.retention}) != len(self.retention):
            raise GovernanceError("context requires one current retention policy per ID")

    def asset(self, asset_id: str) -> AssetRecord:
        """Resolve an exact asset without guessing from a path or source name."""
        for asset in self.assets:
            if asset.asset_id == asset_id:
                return asset
        raise GovernanceError(f"unknown asset: {asset_id}")


def evaluate_data_access(
    context: GovernanceContext,
    asset: AssetRecord,
    intended_use: IntendedUse,
    as_of: datetime,
    *,
    historical_at: datetime | None = None,
) -> Decision:
    """Evaluate rights now and, separately, availability at a simulated historical instant."""
    if not isinstance(context, GovernanceContext) or not isinstance(asset, AssetRecord):
        raise GovernanceError("context and registered asset required")
    aware(as_of, "as_of")
    context.__post_init__()
    asset.__post_init__()
    if context.asset(asset.asset_id) != asset:
        return Decision(Outcome.DENY, ("asset_registry_mismatch",))
    checks = [evaluate_source_access(context.registry, asset, intended_use, as_of)]
    snapshot = next((s for s in context.snapshots if s.snapshot_id == asset.snapshot_id), None)
    if snapshot is None:
        checks.append(Decision(Outcome.DENY, ("snapshot_missing",)))
    elif (
        snapshot.asset_id != asset.asset_id
        or snapshot.source_id != asset.source_id
        or snapshot.source_identity != asset.source_identity
        or snapshot.content_hash != asset.content_hash
        or snapshot.policy_version != asset.policy_version
        or snapshot.data_class is not asset.data_class
        or snapshot.evidence.received_at != asset.acquired_at
    ):
        checks.append(Decision(Outcome.DENY, ("snapshot_asset_mismatch",)))
    else:
        if aware(snapshot.sealed_at) > aware(as_of):
            checks.append(Decision(Outcome.DENY, ("snapshot_not_sealed_at_operation",)))
        if historical_at is not None:
            if aware(historical_at) > aware(as_of):
                checks.append(Decision(Outcome.DENY, ("historical_time_after_operation",)))
            checks.append(evaluate_availability(snapshot, historical_at))
            selected = snapshot_as_of(context.snapshots, asset.asset_id, historical_at)
            if selected is None or selected.snapshot_id != snapshot.snapshot_id:
                checks.append(Decision(Outcome.DENY, ("snapshot_not_current_at_historical_time",)))
    policy = next((p for p in context.retention if p.policy_id == asset.retention_policy_id), None)
    if policy is None:
        checks.append(Decision(Outcome.DENY, ("retention_policy_missing",)))
    else:
        checks.append(evaluate_retention(policy, as_of))
        source = context.registry.get_current(asset.source_id, as_of)
        evidence = (
            next((e for e in source.evidence if e.evidence_id == policy.evidence_ref), None)
            if source is not None
            else None
        )
        if (
            source is None
            or evidence is None
            or evidence.evidence_type != "terms"
            or evidence.source_identity != asset.source_identity
            or evidence.policy_version != asset.policy_version
            or evidence.rights_holder != source.identity.authority
            or aware(evidence.observed_at) > aware(as_of)
            or aware(evidence.valid_from) > aware(as_of)
            or (evidence.valid_until is not None and aware(as_of) >= aware(evidence.valid_until))
        ):
            checks.append(
                Decision(Outcome.NEEDS_REVIEW, ("retention_evidence_missing_or_invalid",))
            )
    return combine_decisions(*checks)


def require_access(
    context: GovernanceContext,
    asset: AssetRecord,
    intended_use: IntendedUse,
    as_of: datetime,
    *,
    historical_at: datetime | None = None,
) -> Decision:
    """Reject before invoking a consumer. No advisory-only bypass flag exists."""
    decision = evaluate_data_access(
        context, asset, intended_use, as_of, historical_at=historical_at
    )
    if not decision.allowed:
        raise GovernanceError("governance rejected: " + ",".join(decision.reasons))
    return decision
