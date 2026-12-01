"""Retention decisions and deletion confined to newly created synthetic fixtures."""

import hashlib
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from quantpilot.governance.contracts import GovernanceError, Outcome
from quantpilot.governance.retention import (
    RetentionPolicy,
    RetentionStatus,
    evaluate_retention,
    preview_deletion,
    run_synthetic_deletion_drill,
    validate_retention_history,
)

BASE = datetime(2026, 1, 1, tzinfo=UTC)


def policy() -> RetentionPolicy:
    return RetentionPolicy("retention-a", "v1", RetentionStatus.PERMANENT, BASE, "self-authored")


def test_retention_statuses_and_expiry_boundary() -> None:
    assert evaluate_retention(policy(), BASE).allowed
    until = replace(policy(), status=RetentionStatus.UNTIL, retain_until=BASE + timedelta(days=1))
    assert evaluate_retention(until, BASE).allowed
    assert evaluate_retention(until, BASE + timedelta(days=1)).outcome is Outcome.DENY
    for status in (RetentionStatus.UNKNOWN, RetentionStatus.REVIEW):
        assert (
            evaluate_retention(replace(policy(), status=status), BASE).outcome
            is Outcome.NEEDS_REVIEW
        )
    assert (
        evaluate_retention(replace(policy(), status=RetentionStatus.EXPIRED), BASE).outcome
        is Outcome.DENY
    )
    conditional = replace(policy(), status=RetentionStatus.CONDITIONAL)
    assert evaluate_retention(conditional, BASE).outcome is Outcome.NEEDS_REVIEW
    assert evaluate_retention(replace(conditional, condition_satisfied=True), BASE).allowed
    assert not evaluate_retention(replace(conditional, condition_satisfied=False), BASE).allowed
    assert not evaluate_retention(policy(), BASE - timedelta(microseconds=1)).allowed


def test_retention_policy_version_changes_preserved() -> None:
    first = policy()
    second = replace(
        first,
        version="v2",
        effective_at=BASE + timedelta(days=2),
        status=RetentionStatus.REVIEW,
        supersedes="v1",
    )
    assert validate_retention_history((second, first)) == (first, second)
    for history in (
        (second,),
        (first, first),
        (first, replace(second, supersedes=None)),
        (first, replace(second, effective_at=BASE)),
    ):
        with pytest.raises(GovernanceError):
            validate_retention_history(history)
    assert first.status is RetentionStatus.PERMANENT


def test_retention_invalid_inputs() -> None:
    for changes in (
        {"effective_at": BASE.replace(tzinfo=None)},
        {"retain_until": BASE},
        {"status": RetentionStatus.UNTIL},
        {"condition_satisfied": True},
        {"supersedes": "v1"},
    ):
        with pytest.raises(GovernanceError):
            replace(policy(), **changes)


def test_deletion_preview_is_pure_and_tracks_descendants(tmp_path: Path) -> None:
    original = tmp_path / "real-user-file.txt"
    original.write_text("keep", encoding="utf-8")
    preview = preview_deletion("raw", ("model", "feature"))
    assert preview.derived_ids == ("feature", "model")
    assert not preview.executable
    assert original.read_text(encoding="utf-8") == "keep"
    for descendants in (("raw",), ("model", "model")):
        with pytest.raises(GovernanceError):
            preview_deletion("raw", descendants)


@pytest.mark.parametrize("failure", [None, 0, 1, 2, 3])
def test_drill_deletes_only_self_created_files_and_restores_failure(
    tmp_path: Path, failure: int | None
) -> None:
    original = tmp_path / "existing-cache.json"
    original.write_bytes(b"private-data-must-remain")
    result = run_synthetic_deletion_drill(tmp_path, fail_after=failure)
    assert result.directory.parent == tmp_path.resolve()
    assert result.directory.name.startswith("quantpilot-synthetic-delete-")
    assert original.read_bytes() == b"private-data-must-remain"
    assert json.loads((result.directory / "audit.json").read_text()) == list(result.audit)
    files = tuple(result.directory.glob("synthetic-*.json"))
    if failure is None:
        assert result.success and not result.restored and files == ()
    else:
        assert not result.success and result.restored and len(files) == 3
        assert "rollback_verified" in result.audit
        for file in files:
            assert json.loads(file.read_text())["synthetic"] is True
            digest = hashlib.sha256(file.read_bytes()).hexdigest()
            assert any(str(file) in entry and digest in entry for entry in result.audit)
    assert len([entry for entry in result.audit if entry.startswith("created:")]) == 3


def test_drill_rejects_existing_file_targets_and_invalid_failure(tmp_path: Path) -> None:
    target = tmp_path / "real-cache"
    target.write_bytes(b"retain")
    for parent in (target, tmp_path / "nonexistent"):
        with pytest.raises(GovernanceError):
            run_synthetic_deletion_drill(parent)
    for failure in (-1, 4, True):
        with pytest.raises(GovernanceError):
            run_synthetic_deletion_drill(tmp_path, fail_after=failure)
    assert target.read_bytes() == b"retain"
