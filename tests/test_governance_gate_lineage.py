"""Integrated negative rights/time/lineage checks, independent of CLI formatting."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from governance_cases import model_options, with_permission

from quantpilot.governance.adapters import build_governed_dataset, fit_governed_model
from quantpilot.governance.contracts import DataClass, GovernanceError, IntendedUse, Outcome
from quantpilot.governance.gate import evaluate_data_access, require_access
from quantpilot.governance.lineage import DataLineage, audit_lineage
from quantpilot.governance.retention import RetentionStatus, preview_deletion
from quantpilot.governance.sources import SourceRegistry
from quantpilot.governance.synthetic import DEMO_AS_OF, make_demo
from quantpilot.governance.temporal import AvailabilityBasis


@pytest.fixture(scope="module")
def demo():
    return make_demo(scenario="noise")


def test_rights_and_historical_time_are_independent(demo):
    asset = demo.context.assets[0]
    assert evaluate_data_access(demo.context, asset, IntendedUse.TRAIN, DEMO_AS_OF).allowed
    old = asset.acquired_at - timedelta(microseconds=1)
    assert not evaluate_data_access(
        demo.context, asset, IntendedUse.TRAIN, DEMO_AS_OF, historical_at=old
    ).allowed
    denied = with_permission(demo, IntendedUse.TRAIN)
    assert not evaluate_data_access(
        denied, asset, IntendedUse.TRAIN, DEMO_AS_OF, historical_at=asset.acquired_at
    ).allowed
    with pytest.raises(GovernanceError):
        require_access(denied, asset, IntendedUse.TRAIN, DEMO_AS_OF)


@pytest.mark.parametrize(
    "field,value",
    [
        ("source_id", "missing"),
        ("source_identity", "f" * 64),
        ("content_hash", "d" * 64),
        ("snapshot_id", "e" * 64),
        ("data_class", DataClass.REAL_UNVERIFIED),
    ],
)
def test_unknown_or_spoofed_identity_is_quarantined(demo, field, value):
    forged = replace(demo.context.assets[0], **{field: value})
    context = replace(demo.context, assets=(forged, *demo.context.assets[1:]))
    assert not evaluate_data_access(context, forged, IntendedUse.RESEARCH, DEMO_AS_OF).allowed


def test_current_policy_change_requires_new_review(demo):
    old = demo.context.registry.records[0]
    revised = replace(old, policy_version="2", effective_at=DEMO_AS_OF)
    context = replace(
        demo.context, registry=SourceRegistry((*demo.context.registry.records, revised))
    )
    decision = evaluate_data_access(context, context.assets[0], IntendedUse.TRAIN, DEMO_AS_OF)
    assert not decision.allowed and "source_policy_changed" in decision.reasons


def test_retention_expiry_unknown_and_unbound_reference(demo):
    policy = demo.context.retention[0]
    for changed in (
        replace(policy, status=RetentionStatus.UNTIL, retain_until=DEMO_AS_OF),
        replace(policy, status=RetentionStatus.UNKNOWN),
        replace(policy, evidence_ref="unrelated-unverified-reference"),
    ):
        context = replace(demo.context, retention=(changed, *demo.context.retention[1:]))
        assert not evaluate_data_access(
            context, context.assets[0], IntendedUse.RESEARCH, DEMO_AS_OF
        ).allowed


def test_unsealed_and_future_operation_evidence_rejected(demo):
    asset = demo.context.assets[0]
    original = next(s for s in demo.context.snapshots if s.snapshot_id == asset.snapshot_id)
    future = replace(original, sealed_at=DEMO_AS_OF + timedelta(days=1))
    changed = replace(asset, snapshot_id=future.snapshot_id)
    context = replace(
        demo.context,
        assets=(changed, *demo.context.assets[1:]),
        snapshots=tuple(s for s in demo.context.snapshots if s != original) + (future,),
    )
    assert not evaluate_data_access(context, changed, IntendedUse.RESEARCH, DEMO_AS_OF).allowed
    assert not evaluate_data_access(
        demo.context,
        asset,
        IntendedUse.RESEARCH,
        DEMO_AS_OF,
        historical_at=DEMO_AS_OF + timedelta(days=1),
    ).allowed


def test_new_revision_does_not_rewrite_frozen_old_query(demo):
    asset = demo.context.assets[0]
    old = next(s for s in demo.context.snapshots if s.snapshot_id == asset.snapshot_id)
    late = DEMO_AS_OF - timedelta(days=1)
    evidence = replace(
        old.evidence,
        received_at=late,
        available_at=late,
        recorded_at=late,
        revision_at=late,
        revision_known_at=late,
    )
    new = replace(
        old,
        revision=2,
        supersedes=old.snapshot_id,
        content_hash="b" * 64,
        evidence=evidence,
        sealed_at=late,
    )
    context = replace(demo.context, snapshots=(*demo.context.snapshots, new))
    assert evaluate_data_access(
        context, asset, IntendedUse.RESEARCH, DEMO_AS_OF, historical_at=asset.acquired_at
    ).allowed
    decision = evaluate_data_access(
        context, asset, IntendedUse.RESEARCH, DEMO_AS_OF, historical_at=late
    )
    assert "snapshot_not_current_at_historical_time" in decision.reasons


def test_current_import_cannot_become_historical_receipt(demo):
    old = demo.context.snapshots[0]
    with pytest.raises(GovernanceError, match="synthetic basis"):
        replace(old, evidence=replace(old.evidence, basis=AvailabilityBasis.IMPORT))


def test_missing_transform_and_unknown_parent_rejected(demo):
    built = build_governed_dataset(demo.sources, demo.price_bindings, demo.context, DEMO_AS_OF)
    nodes = built.lineage.nodes
    with pytest.raises(GovernanceError, match="transformation"):
        DataLineage((*nodes[:-2], replace(nodes[-1], parents=(nodes[0].artifact_id,))))
    with pytest.raises(GovernanceError, match="missing|cyclic"):
        DataLineage((*nodes[:-1], replace(nodes[-1], parents=("missing",))))
    affected = built.lineage.affected(demo.context.assets[0].asset_id)
    assert affected[-1] == built.artifact_id and len(affected) == 3
    preview = preview_deletion(demo.context.assets[0].asset_id, affected[1:])
    assert not preview.executable and built.artifact_id in preview.derived_ids


def test_lineage_cannot_claim_creation_before_receipt(demo):
    built = build_governed_dataset(demo.sources, demo.price_bindings, demo.context, DEMO_AS_OF)
    nodes = built.lineage.nodes
    forged = DataLineage(
        (replace(nodes[0], created_at=datetime(1980, 1, 1, tzinfo=UTC)), *nodes[1:])
    )
    with pytest.raises(GovernanceError, match="predates"):
        audit_lineage(forged, demo.context, built.artifact_id, IntendedUse.RESEARCH, DEMO_AS_OF)


def test_model_lineage_rechecks_train_and_scoped_derived_rights(demo):
    built = fit_governed_model(
        demo.sources, demo.price_bindings, demo.context, DEMO_AS_OF, **model_options(demo)
    )
    assert audit_lineage(
        built.lineage, demo.context, built.artifact_id, IntendedUse.DISPLAY, DEMO_AS_OF
    ).allowed
    # Raw display denial does not invent a derived-model display restriction.
    raw_denied = with_permission(demo, IntendedUse.DISPLAY)
    assert audit_lineage(
        built.lineage, raw_denied, built.artifact_id, IntendedUse.DISPLAY, DEMO_AS_OF
    ).allowed
    training_denied = with_permission(demo, IntendedUse.TRAIN)
    assert not audit_lineage(
        built.lineage, training_denied, built.artifact_id, IntendedUse.DISPLAY, DEMO_AS_OF
    ).allowed
    records = tuple(replace(r, derived_permissions=()) for r in demo.context.registry.records)
    unknown = replace(demo.context, registry=SourceRegistry(records))
    assert not audit_lineage(
        built.lineage, unknown, built.artifact_id, IntendedUse.DISPLAY, DEMO_AS_OF
    ).allowed
    with pytest.raises(GovernanceError, match="training identity"):
        DataLineage(
            (*built.lineage.nodes[:-1], replace(built.lineage.nodes[-1], training_hash="f" * 64))
        )


def test_review_is_never_executable():
    from quantpilot.governance.contracts import Decision, combine_decisions

    assert not Decision(Outcome.NEEDS_REVIEW, ("unknown",)).allowed
    assert not combine_decisions().allowed


@pytest.mark.parametrize(
    "allowed,blocked",
    [
        (IntendedUse.DISPLAY, IntendedUse.TRAIN),
        (IntendedUse.RESEARCH, IntendedUse.REDISTRIBUTE),
    ],
)
def test_permission_for_one_use_never_implies_another(demo, allowed, blocked):
    context = with_permission(demo, blocked)
    asset = context.assets[0]
    assert evaluate_data_access(context, asset, allowed, DEMO_AS_OF).allowed
    assert not evaluate_data_access(context, asset, blocked, DEMO_AS_OF).allowed
