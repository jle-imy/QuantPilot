"""Independent temporal boundary and revision-history examples."""

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta, timezone

import pytest

from quantpilot.governance.contracts import DataClass, GovernanceError, Outcome
from quantpilot.governance.temporal import (
    AvailabilityBasis,
    AvailabilityEvidence,
    PointInTimeSnapshot,
    evaluate_availability,
    snapshot_as_of,
    validate_snapshot_chain,
)

BASE = datetime(2026, 1, 2, 8, tzinfo=UTC)


def evidence(at: datetime = BASE, *, revision: bool = False) -> AvailabilityEvidence:
    return AvailabilityEvidence(
        date(2026, 1, 1),
        at - timedelta(days=1),
        None,
        at,
        at,
        at - timedelta(hours=1) if revision else None,
        at if revision else None,
        at,
        AvailabilityBasis.SYNTHETIC,
        "self-authored-fixture",
    )


def snapshot() -> PointInTimeSnapshot:
    return PointInTimeSnapshot(
        "asset-a",
        "source-a",
        "a" * 64,
        "b" * 64,
        "policy-v1",
        DataClass.SYNTHETIC,
        1,
        None,
        evidence(),
        BASE,
    )


def revision(prior: PointInTimeSnapshot) -> PointInTimeSnapshot:
    at = prior.evidence.received_at + timedelta(days=1)
    return replace(
        prior,
        content_hash="c" * 64,
        revision=prior.revision + 1,
        supersedes=prior.snapshot_id,
        evidence=evidence(at, revision=True),
        sealed_at=at,
    )


def test_actual_receipt_not_publication_and_exact_boundary() -> None:
    item = snapshot()
    assert evaluate_availability(item, BASE - timedelta(microseconds=1)).outcome is Outcome.DENY
    assert evaluate_availability(item, BASE).allowed
    assert snapshot_as_of((item,), item.asset_id, BASE - timedelta(hours=12)) is None
    offset = timezone(timedelta(hours=8))
    assert snapshot_as_of((item,), item.asset_id, BASE.astimezone(offset)) == item


def test_prefix_identity_and_revision_visibility() -> None:
    first = snapshot()
    second = revision(first)
    assert validate_snapshot_chain((first, second)) == (first, second)
    assert snapshot_as_of((first, second), first.asset_id, BASE) == first
    assert snapshot_as_of((first,), first.asset_id, BASE).snapshot_id == first.snapshot_id  # type: ignore[union-attr]
    assert snapshot_as_of((first, second), first.asset_id, second.sealed_at) == second
    assert first.snapshot_id != second.snapshot_id
    assert validate_snapshot_chain((first, first, second)) == (first, second)


def test_reject_reverse_missing_duplicate_content_and_cycle() -> None:
    first = snapshot()
    second = revision(first)
    bad_chains = (
        (second, first),
        (second,),
        (first, replace(second, content_hash=first.content_hash)),
        (first, replace(second, supersedes="d" * 64)),
        (first, replace(second, revision=3)),
        (first, replace(second, evidence=evidence(BASE, revision=True))),
        (first, replace(second, source_identity="e" * 64)),
        (first, replace(second, evidence=replace(second.evidence, economic_date=date(2026, 1, 2)))),
    )
    for chain in bad_chains:
        with pytest.raises(GovernanceError):
            validate_snapshot_chain(chain)


def test_independent_assets_also_reject_append_backfill() -> None:
    first = snapshot()
    later = replace(
        first,
        asset_id="other",
        evidence=evidence(BASE + timedelta(days=2)),
        sealed_at=BASE + timedelta(days=2),
    )
    with pytest.raises(GovernanceError, match="append order"):
        validate_snapshot_chain((later, first))


def test_import_does_not_create_historical_receipt() -> None:
    imported = replace(evidence(), basis=AvailabilityBasis.IMPORT)
    item = replace(snapshot(), data_class=DataClass.REAL_UNVERIFIED, evidence=imported)
    assert not evaluate_availability(item, BASE - timedelta(days=1)).allowed
    assert evaluate_availability(item, BASE).allowed
    with pytest.raises(GovernanceError, match="historical import"):
        replace(imported, received_at=BASE - timedelta(hours=1))
    with pytest.raises(GovernanceError, match="actual receipt"):
        replace(imported, basis=AvailabilityBasis.RECEIPT, received_at=BASE - timedelta(hours=1))


def test_unknown_basis_review_and_classification_matching() -> None:
    item = replace(
        snapshot(),
        data_class=DataClass.UNKNOWN,
        evidence=replace(evidence(), basis=AvailabilityBasis.UNKNOWN),
    )
    assert evaluate_availability(item, BASE).outcome is Outcome.NEEDS_REVIEW
    with pytest.raises(GovernanceError, match="classification"):
        replace(snapshot(), data_class=DataClass.REAL_VERIFIED)


def test_later_recording_is_not_historically_visible_but_later_seal_is_allowed() -> None:
    later = BASE + timedelta(days=1)
    item = replace(snapshot(), evidence=replace(evidence(), recorded_at=later), sealed_at=later)
    assert not evaluate_availability(item, BASE).allowed
    assert snapshot_as_of((item,), item.asset_id, BASE) is None
    assert snapshot_as_of((item,), item.asset_id, later) == item
    contemporaneous_log = replace(snapshot(), sealed_at=later)
    assert evaluate_availability(contemporaneous_log, BASE).allowed


@pytest.mark.parametrize("field", ["published_at", "received_at", "available_at", "recorded_at"])
def test_naive_timestamps_rejected(field: str) -> None:
    with pytest.raises(GovernanceError, match="timezone"):
        replace(evidence(), **{field: BASE.replace(tzinfo=None)})


def test_invalid_time_relations_and_revision_metadata() -> None:
    for changes in (
        {"published_at": BASE + timedelta(seconds=1)},
        {"first_visible_at": BASE + timedelta(seconds=1)},
        {"available_at": BASE - timedelta(seconds=1)},
        {"recorded_at": BASE - timedelta(seconds=1)},
        {"revision_at": BASE},
        {"economic_date": BASE},
    ):
        with pytest.raises(GovernanceError):
            replace(evidence(), **changes)
    with pytest.raises(GovernanceError):
        replace(snapshot(), sealed_at=BASE - timedelta(seconds=1))
    with pytest.raises(GovernanceError):
        replace(snapshot(), revision=True)


def test_processing_delay_is_distinct_from_contemporaneous_receipt_record():
    later = BASE + timedelta(minutes=5)
    received = replace(evidence(), basis=AvailabilityBasis.RECEIPT, available_at=later)
    item = replace(
        snapshot(), data_class=DataClass.REAL_UNVERIFIED, evidence=received, sealed_at=later
    )
    assert not evaluate_availability(item, BASE).allowed
    assert evaluate_availability(item, later).allowed
    assert item.evidence.recorded_at == item.evidence.received_at
