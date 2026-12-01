"""Offline source rights checks use authored fixtures, never external credentials."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from quantpilot.governance.contracts import (
    AssetRecord,
    DataClass,
    GovernanceError,
    IntendedUse,
    Outcome,
    PermissionStatus,
    SourceIdentity,
)
from quantpilot.governance.sources import (
    DataSourceRecord,
    SourceRegistry,
    TermsEvidence,
    UsePermission,
    evaluate_source_access,
)

NOW = datetime(2026, 11, 15, tzinfo=UTC)
BEFORE = NOW - timedelta(days=1)
AFTER = NOW + timedelta(days=1)


def fixture() -> tuple[DataSourceRecord, AssetRecord]:
    identity = SourceIdentity(
        "QuantPilot", "fixture", "authored", "synthetic", "synthetic_fixture", "memory", "1"
    )
    authorship = TermsEvidence(
        "author",
        identity.identity_hash,
        "p1",
        "synthetic_authorship",
        "QuantPilot",
        "local:fixture",
        "Original deterministic test data",
        BEFORE,
        BEFORE,
    )
    terms = TermsEvidence(
        "terms",
        identity.identity_hash,
        "p1",
        "terms",
        "QuantPilot",
        "local:terms",
        "Allow local research",
        BEFORE,
        BEFORE,
        intended_uses=(IntendedUse.RESEARCH,),
    )
    permission = UsePermission(
        IntendedUse.RESEARCH, PermissionStatus.VERIFIED_PERMITTED, ("terms",), BEFORE
    )
    record = DataSourceRecord(
        "fixture", identity, DataClass.SYNTHETIC, "p1", BEFORE, (authorship, terms), (permission,)
    )
    asset = AssetRecord(
        "a",
        "fixture",
        identity.identity_hash,
        "p1",
        DataClass.SYNTHETIC,
        "a" * 64,
        "b" * 64,
        BEFORE,
        "retention",
    )
    return record, asset


def test_authored_synthetic_and_exact_use() -> None:
    record, asset = fixture()
    registry = SourceRegistry((record,))
    result = evaluate_source_access(registry, asset, IntendedUse.RESEARCH, NOW)
    assert result.allowed
    assert set(result.evidence_ids) == {"author", "terms"}
    assert not evaluate_source_access(registry, asset, IntendedUse.TRAIN, NOW).allowed
    assert not evaluate_source_access(SourceRegistry(), asset, IntendedUse.RESEARCH, NOW).allowed


def test_identity_class_and_unknown_source_fail_closed() -> None:
    record, asset = fixture()
    registry = SourceRegistry((record,))
    for change in (
        {"source_identity": "f" * 64},
        {"data_class": DataClass.REAL_VERIFIED},
        {"data_class": DataClass.UNKNOWN},
        {"source_id": "unknown"},
    ):
        assert not evaluate_source_access(
            registry, replace(asset, **change), IntendedUse.RESEARCH, NOW
        ).allowed


def test_synthetic_requires_method_and_authorship() -> None:
    record, asset = fixture()
    for bad in (
        replace(record, evidence=record.evidence[1:]),
        replace(record, identity=replace(record.identity, acquisition_method="http")),
    ):
        assert not evaluate_source_access(
            SourceRegistry((bad,)), asset, IntendedUse.RESEARCH, NOW
        ).allowed


@pytest.mark.parametrize("status", list(PermissionStatus))
def test_permission_states(status: PermissionStatus) -> None:
    record, asset = fixture()
    permission = replace(record.permissions[0], status=status)
    result = evaluate_source_access(
        SourceRegistry((replace(record, permissions=(permission,)),)),
        asset,
        IntendedUse.RESEARCH,
        NOW,
    )
    assert result.allowed == (status is PermissionStatus.VERIFIED_PERMITTED)


def test_conflicting_permissions_require_review() -> None:
    record, asset = fixture()
    denied = replace(record.permissions[0], status=PermissionStatus.VERIFIED_DENIED)
    result = evaluate_source_access(
        SourceRegistry((replace(record, permissions=record.permissions + (denied,)),)),
        asset,
        IntendedUse.RESEARCH,
        NOW,
    )
    assert result.outcome is Outcome.NEEDS_REVIEW


@pytest.mark.parametrize(
    "change",
    [
        {"valid_until": NOW},
        {"valid_from": AFTER},
        {"observed_at": AFTER},
        {"source_identity": "f" * 64},
        {"policy_version": "other"},
        {"rights_holder": "other"},
        {"intended_uses": (IntendedUse.ACCESS,)},
    ],
)
def test_evidence_binding_and_time(change: dict[str, object]) -> None:
    record, asset = fixture()
    terms = replace(record.evidence[1], **change)
    bad = replace(record, evidence=(record.evidence[0], terms))
    assert not evaluate_source_access(
        SourceRegistry((bad,)), asset, IntendedUse.RESEARCH, NOW
    ).allowed


def test_new_policy_does_not_reauthorize_old_assets() -> None:
    record, asset = fixture()
    newer = replace(record, policy_version="p2", effective_at=NOW)
    registry = SourceRegistry((newer, record))
    assert evaluate_source_access(registry, asset, IntendedUse.RESEARCH, BEFORE).allowed
    assert (
        evaluate_source_access(registry, asset, IntendedUse.RESEARCH, NOW).outcome
        is Outcome.NEEDS_REVIEW
    )
    assert len(registry.records) == 2
    with pytest.raises(GovernanceError):
        registry.register(record)
    with pytest.raises(GovernanceError):
        registry.register(replace(record, policy_version="conflict"))


def test_real_verified_needs_separate_identity_evidence() -> None:
    record, asset = fixture()
    identity = replace(record.identity, source_type="licensed", acquisition_method="manual")
    terms = replace(record.evidence[1], source_identity=identity.identity_hash)
    real = replace(record, identity=identity, data_class=DataClass.REAL_VERIFIED, evidence=(terms,))
    asset = replace(
        asset, source_identity=identity.identity_hash, data_class=DataClass.REAL_VERIFIED
    )
    assert not evaluate_source_access(
        SourceRegistry((real,)), asset, IntendedUse.RESEARCH, NOW
    ).allowed
    identity_evidence = replace(terms, evidence_id="identity", evidence_type="identity")
    real = replace(real, evidence=(terms, identity_evidence))
    assert evaluate_source_access(SourceRegistry((real,)), asset, IntendedUse.RESEARCH, NOW).allowed


def test_synthetic_origin_cannot_claim_real_verification():
    record, asset = fixture()
    identity_evidence = replace(record.evidence[0], evidence_type="identity")
    fake = replace(
        record, data_class=DataClass.REAL_VERIFIED, evidence=(identity_evidence, record.evidence[1])
    )
    asset = replace(asset, data_class=DataClass.REAL_VERIFIED)
    decision = evaluate_source_access(SourceRegistry((fake,)), asset, IntendedUse.RESEARCH, NOW)
    assert decision.outcome is Outcome.DENY


def test_validation_rejects_bad_inputs() -> None:
    record, asset = fixture()
    with pytest.raises(GovernanceError):
        replace(record.evidence[0], valid_until=BEFORE)
    with pytest.raises(GovernanceError):
        replace(record.evidence[0], evidence_type="bool")
    with pytest.raises(GovernanceError):
        replace(record, evidence=record.evidence + (record.evidence[0],))
    with pytest.raises(GovernanceError):
        replace(record.permissions[0], evidence_ids=())
    with pytest.raises(GovernanceError):
        evaluate_source_access(
            SourceRegistry((record,)), asset, IntendedUse.RESEARCH, NOW.replace(tzinfo=None)
        )


def test_permission_expiry_future_and_missing_reference() -> None:
    record, asset = fixture()
    for change in ({"valid_until": NOW}, {"valid_from": AFTER}, {"evidence_ids": ("absent",)}):
        changed = replace(record, permissions=(replace(record.permissions[0], **change),))
        assert not evaluate_source_access(
            SourceRegistry((changed,)), asset, IntendedUse.RESEARCH, NOW
        ).allowed


@pytest.mark.parametrize(
    "target,field,value",
    [
        ("identity", "authority", ""),
        ("evidence", "evidence_id", []),
        ("evidence", "intended_uses", ("research",)),
        ("permission", "status", "verified_permitted"),
        ("record", "effective_at", "today"),
        ("asset", "data_class", "synthetic"),
    ],
)
def test_boundary_revalidates_nested_frozen_objects(target: str, field: str, value: object) -> None:
    record, asset = fixture()
    registry = SourceRegistry((record,))
    objects = {
        "identity": record.identity,
        "evidence": record.evidence[1],
        "permission": record.permissions[0],
        "record": record,
        "asset": asset,
    }
    object.__setattr__(objects[target], field, value)
    with pytest.raises(GovernanceError):
        evaluate_source_access(registry, asset, IntendedUse.RESEARCH, NOW)
    if target != "asset":
        with pytest.raises(GovernanceError):
            SourceRegistry((record,))
