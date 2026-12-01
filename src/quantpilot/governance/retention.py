"""Versioned retention decisions and isolated, self-created synthetic deletion drills."""

import hashlib
import json
import stat
import tempfile
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from pathlib import Path

from quantpilot.governance.contracts import Decision, GovernanceError, Outcome, aware, text_field


class RetentionStatus(StrEnum):
    PERMANENT = "permanent"
    UNTIL = "until"
    CONDITIONAL = "conditional"
    UNKNOWN = "unknown"
    EXPIRED = "expired"
    REVIEW = "review"


@dataclass(frozen=True, slots=True)
class RetentionPolicy:
    policy_id: str
    version: str
    status: RetentionStatus
    effective_at: datetime
    evidence_ref: str
    retain_until: datetime | None = None
    condition_satisfied: bool | None = None
    supersedes: str | None = None

    def __post_init__(self) -> None:
        for name in ("policy_id", "version", "evidence_ref"):
            text_field(getattr(self, name), name)
        aware(self.effective_at, "effective_at")
        if not isinstance(self.status, RetentionStatus):
            raise GovernanceError("retention status must be explicit")
        if self.supersedes is not None:
            text_field(self.supersedes, "supersedes")
            if self.supersedes == self.version:
                raise GovernanceError("retention policy cannot supersede itself")
        if self.retain_until is not None:
            if aware(self.retain_until, "retain_until") <= aware(self.effective_at):
                raise GovernanceError("retention deadline must follow policy effective time")
        if (self.status is RetentionStatus.UNTIL) != (self.retain_until is not None):
            raise GovernanceError("only until retention requires a deadline")
        if self.condition_satisfied is not None and type(self.condition_satisfied) is not bool:
            raise GovernanceError("retention condition must be bool or unknown")
        if self.status is not RetentionStatus.CONDITIONAL and self.condition_satisfied is not None:
            raise GovernanceError("condition evidence requires conditional retention")


def validate_retention_history(
    policies: tuple[RetentionPolicy, ...],
) -> tuple[RetentionPolicy, ...]:
    """Preserve explicit predecessor versions; reject branching and retroactive changes."""
    if not isinstance(policies, tuple) or len(policies) > 10000:
        raise GovernanceError("retention history must be a bounded tuple")
    for policy in policies:
        if not isinstance(policy, RetentionPolicy):
            raise GovernanceError("invalid retention policy")
        policy.__post_init__()
    ordered = tuple(sorted(policies, key=lambda p: (p.policy_id, aware(p.effective_at))))
    previous: dict[str, RetentionPolicy] = {}
    seen: set[tuple[str, str]] = set()
    for policy in ordered:
        key = (policy.policy_id, policy.version)
        if key in seen:
            raise GovernanceError("duplicate retention version")
        seen.add(key)
        prior = previous.get(policy.policy_id)
        if prior is None:
            if policy.supersedes is not None:
                raise GovernanceError("missing retention predecessor")
        elif policy.supersedes != prior.version or aware(policy.effective_at) <= aware(
            prior.effective_at
        ):
            raise GovernanceError("broken retention version history")
        previous[policy.policy_id] = policy
    return ordered


def evaluate_retention(policy: RetentionPolicy, as_of: datetime) -> Decision:
    """Fail closed on unknown conditions, review, expiry and not-yet-effective policy."""
    policy.__post_init__()
    instant = aware(as_of, "as_of")
    refs = (policy.evidence_ref,)
    if instant < aware(policy.effective_at):
        return Decision(Outcome.DENY, ("retention_not_effective",), refs)
    if policy.status is RetentionStatus.EXPIRED or (
        policy.retain_until is not None and instant >= aware(policy.retain_until)
    ):
        return Decision(Outcome.DENY, ("retention_expired",), refs)
    if policy.status in (RetentionStatus.UNKNOWN, RetentionStatus.REVIEW):
        return Decision(Outcome.NEEDS_REVIEW, ("retention_needs_review",), refs)
    if policy.status is RetentionStatus.CONDITIONAL:
        if policy.condition_satisfied is None:
            return Decision(Outcome.NEEDS_REVIEW, ("retention_condition_unknown",), refs)
        if not policy.condition_satisfied:
            return Decision(Outcome.DENY, ("retention_condition_failed",), refs)
    return Decision(Outcome.ALLOW, ("retention_permitted",), refs)


@dataclass(frozen=True, slots=True)
class DeletionPreview:
    asset_id: str
    derived_ids: tuple[str, ...]
    executable: bool = False


def preview_deletion(asset_id: str, derived_ids: tuple[str, ...] = ()) -> DeletionPreview:
    """Report caller-supplied lineage descendants without resolving or touching files."""
    text_field(asset_id, "asset_id")
    if not isinstance(derived_ids, tuple) or len(derived_ids) > 10000:
        raise GovernanceError("derived_ids must be a bounded tuple")
    for item in derived_ids:
        text_field(item, "derived_id")
    if asset_id in derived_ids or len(set(derived_ids)) != len(derived_ids):
        raise GovernanceError("deletion descendants must be unique and exclude root")
    return DeletionPreview(asset_id, tuple(sorted(derived_ids)))


@dataclass(frozen=True, slots=True)
class DeletionDrillResult:
    directory: Path
    success: bool
    restored: bool
    audit: tuple[str, ...]


def _unsafe_path(path: Path) -> bool:
    """Reject symbolic links and Windows junctions/reparse points, including ancestors."""
    for component in (path, *path.parents):
        info = component.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & getattr(
            stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400
        ):
            return True
    return False


def run_synthetic_deletion_drill(
    parent: Path, *, fail_after: int | None = None
) -> DeletionDrillResult:
    """Create private fixtures, delete only those fixtures, restore on simulated/OS failure.

    The API accepts no file targets. The caller owns the resulting dedicated directory;
    its audit persists after successful deletion or rollback. No real-data deletion exists.
    """
    if not isinstance(parent, Path) or not parent.is_dir() or _unsafe_path(parent.absolute()):
        raise GovernanceError("drill parent must be an existing non-symlink directory")
    if fail_after is not None and (type(fail_after) is not int or not 0 <= fail_after <= 3):
        raise GovernanceError("fail_after must be 0..3 or None")
    root = Path(tempfile.mkdtemp(prefix="quantpilot-synthetic-delete-", dir=parent)).resolve()
    if root.parent != parent.resolve():
        raise GovernanceError("synthetic directory escaped parent")
    payloads = {
        "synthetic-source.json": b'{"synthetic":true,"kind":"source"}',
        "synthetic-feature.json": b'{"synthetic":true,"kind":"feature"}',
        "synthetic-model.json": b'{"synthetic":true,"kind":"model"}',
    }
    audit = ["created_exclusive_synthetic_directory", "created_three_synthetic_artifacts"]
    for name, payload in payloads.items():
        target = root / name
        with target.open("xb") as handle:
            handle.write(payload)
        if _unsafe_path(target) or target.read_bytes() != payload:
            raise GovernanceError("synthetic fixture identity verification failed")
        audit.append(f"created:{target}:sha256={hashlib.sha256(payload).hexdigest()}")
    deleted = 0
    success = True
    restored = False
    try:
        for name in payloads:
            if fail_after == deleted:
                raise OSError("synthetic injected deletion failure")
            target = root / name
            if _unsafe_path(target) or target.resolve().parent != root:
                raise OSError("synthetic target escaped dedicated directory")
            if target.read_bytes() != payloads[name]:
                raise OSError("synthetic target content changed")
            target.unlink()
            deleted += 1
            audit.append(f"deleted:{target}")
        if fail_after == deleted:
            raise OSError("synthetic injected deletion failure")
    except OSError as exc:
        success = False
        audit.append(f"deletion_failed:{type(exc).__name__}")
        try:
            for name, payload in payloads.items():
                target = root / name
                if target.resolve().parent != root or (target.exists() and _unsafe_path(target)):
                    raise OSError("rollback target escaped dedicated directory")
                if target.exists() and target.read_bytes() != payload:
                    raise OSError("rollback refuses changed synthetic content")
                target.write_bytes(payload)
                audit.append(f"restored:{target}:sha256={hashlib.sha256(payload).hexdigest()}")
            restored = all((root / name).read_bytes() == data for name, data in payloads.items())
            audit.append("rollback_verified" if restored else "rollback_verification_failed")
        except OSError as rollback_error:
            audit.append(f"rollback_failed:{type(rollback_error).__name__}")
            (root / "audit.json").write_text(json.dumps(audit), encoding="utf-8")
            raise GovernanceError(
                "synthetic deletion rollback failed; inspect audit"
            ) from rollback_error
    else:
        audit.append("deletion_complete")
    (root / "audit.json").write_text(json.dumps(audit), encoding="utf-8")
    return DeletionDrillResult(root, success, restored, tuple(audit))
