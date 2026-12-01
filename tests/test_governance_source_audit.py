"""Independent source-agent audit of temporal and retention boundaries."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from quantpilot.governance.contracts import DataClass, GovernanceError, Outcome
from quantpilot.governance.retention import (
    RetentionPolicy,
    RetentionStatus,
    evaluate_retention,
    preview_deletion,
    run_synthetic_deletion_drill,
)
from quantpilot.governance.temporal import (
    AvailabilityBasis,
    AvailabilityEvidence,
    PointInTimeSnapshot,
    evaluate_availability,
    snapshot_as_of,
)

AT = datetime(2026, 11, 15, tzinfo=UTC)
LATER = AT + timedelta(days=1)


def snapshot(*, recorded: datetime, sealed: datetime) -> PointInTimeSnapshot:
    evidence = AvailabilityEvidence(
        AT.date(),
        AT,
        AT,
        AT,
        AT,
        None,
        None,
        recorded,
        AvailabilityBasis.SYNTHETIC,
        "local:independent-audit",
    )
    return PointInTimeSnapshot(
        "a",
        "source",
        "a" * 64,
        "b" * 64,
        "p1",
        DataClass.SYNTHETIC,
        1,
        None,
        evidence,
        sealed,
    )


def test_future_recording_is_not_available() -> None:
    item = snapshot(recorded=LATER, sealed=LATER)
    assert not evaluate_availability(item, AT).allowed
    assert snapshot_as_of((item,), "a", AT) is None


def test_later_seal_can_reconstruct_contemporaneous_recording() -> None:
    item = snapshot(recorded=AT, sealed=LATER)
    assert evaluate_availability(item, AT).allowed
    assert snapshot_as_of((item,), "a", AT) == item


def test_receipt_import_cannot_backfill_actual_receipt() -> None:
    for basis in (AvailabilityBasis.RECEIPT, AvailabilityBasis.IMPORT):
        with pytest.raises(GovernanceError):
            AvailabilityEvidence(
                AT.date(), AT, AT, AT, AT, None, None, LATER, basis, "local:import"
            )


def test_exact_retention_deadline_and_condition() -> None:
    policy = RetentionPolicy("p", "1", RetentionStatus.UNTIL, AT, "local:terms", LATER)
    assert evaluate_retention(policy, AT).allowed
    assert evaluate_retention(policy, LATER).outcome is Outcome.DENY
    for condition, expected in ((None, Outcome.NEEDS_REVIEW), (False, Outcome.DENY)):
        conditional = RetentionPolicy(
            "p",
            "1",
            RetentionStatus.CONDITIONAL,
            AT,
            "local:terms",
            condition_satisfied=condition,
        )
        assert evaluate_retention(conditional, AT).outcome is expected


def test_deletion_only_touches_created_fixtures(tmp_path: Path) -> None:
    sentinel = tmp_path / "unrelated.txt"
    sentinel.write_text("unchanged", encoding="utf-8")
    preview = preview_deletion("a", ("model", "feature"))
    assert not preview.executable
    result = run_synthetic_deletion_drill(tmp_path, fail_after=2)
    assert not result.success
    assert result.restored
    assert sentinel.read_text(encoding="utf-8") == "unchanged"
    assert result.directory.parent == tmp_path
    assert (result.directory / "audit.json").is_file()
    assert len(tuple(result.directory.glob("synthetic-*.json"))) == 3
