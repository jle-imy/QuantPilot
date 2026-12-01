"""Offline JSON governance inspection. Only explicitly requested demos execute consumers."""

import argparse
import json
import sys
from dataclasses import replace
from datetime import datetime, timedelta
from typing import NoReturn

from quantpilot.errors import DataValidationError
from quantpilot.governance.adapters import build_governed_dataset, build_governed_fusion
from quantpilot.governance.contracts import (
    DataClass,
    GovernanceError,
    IntendedUse,
    PermissionStatus,
)
from quantpilot.governance.gate import GovernanceContext, evaluate_data_access
from quantpilot.governance.lineage import audit_lineage
from quantpilot.governance.retention import evaluate_retention, preview_deletion
from quantpilot.governance.sources import SourceRegistry
from quantpilot.governance.synthetic import DEMO_AS_OF, DISCLAIMER, GovernanceDemo, make_demo
from quantpilot.governance.temporal import evaluate_availability, validate_snapshot_chain
from quantpilot.research.contracts import json_value

_COMMANDS = (
    "sources",
    "permissions",
    "access",
    "report",
    "lineage",
    "availability",
    "snapshots",
    "retention",
    "delete-preview",
    "counterexamples",
    "demo",
)


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        raise GovernanceError(message)


def _changed(demo: GovernanceDemo, status: PermissionStatus) -> GovernanceContext:
    records = tuple(
        replace(r, permissions=tuple(replace(p, status=status) for p in r.permissions))
        for r in demo.context.registry.records
    )
    return replace(demo.context, registry=SourceRegistry(records))


def counterexamples(demo: GovernanceDemo, as_of: datetime) -> dict[str, object]:
    """Check violations with authored metadata, never with outside data or credentials."""
    original = demo.context
    asset = original.assets[0]
    outcomes = []
    for name, status in (
        ("unknown_permission", PermissionStatus.UNVERIFIED),
        ("explicit_denial", PermissionStatus.VERIFIED_DENIED),
        ("review_required", PermissionStatus.NEEDS_REVIEW),
        ("expired_permission", PermissionStatus.EXPIRED),
    ):
        decision = evaluate_data_access(_changed(demo, status), asset, IntendedUse.TRAIN, as_of)
        outcomes.append({"case": name, "blocked": not decision.allowed, "decision": decision})
    for name, modified in (
        ("source_identity_spoof", replace(asset, source_identity="f" * 64)),
        ("unknown_source", replace(asset, source_id="unregistered")),
        ("real_claim_in_synthetic", replace(asset, data_class=DataClass.REAL_UNVERIFIED)),
    ):
        context = replace(original, assets=(modified, *original.assets[1:]))
        decision = evaluate_data_access(context, modified, IntendedUse.TRAIN, as_of)
        outcomes.append({"case": name, "blocked": not decision.allowed, "decision": decision})
    decision = evaluate_data_access(
        original,
        asset,
        IntendedUse.TRAIN,
        as_of,
        historical_at=asset.acquired_at - timedelta(microseconds=1),
    )
    outcomes.append(
        {"case": "before_actual_receipt", "blocked": not decision.allowed, "decision": decision}
    )
    return {"cases": outcomes, "all_blocked": all(c["blocked"] for c in outcomes)}


def main(argv: list[str] | None = None) -> int:
    """Inspect explicit synthetic cases; denials/review exit 4, invalid input exits 2."""
    parser = _Parser(description=DISCLAIMER)
    parser.add_argument("command", nargs="?", choices=_COMMANDS, default="sources")
    parser.add_argument("--asset", help="exact synthetic asset ID; defaults to first demo price")
    parser.add_argument("--use", choices=tuple(u.value for u in IntendedUse), default="research")
    parser.add_argument("--as-of", default=DEMO_AS_OF.isoformat())
    parser.add_argument("--historical-at")
    try:
        args = parser.parse_args(argv)
        at = datetime.fromisoformat(args.as_of)
        demo = make_demo(scenario="multi", observations=40)
        context = demo.context
        asset = context.asset(args.asset) if args.asset else context.assets[0]
        use = IntendedUse(args.use)
        historical = datetime.fromisoformat(args.historical_at) if args.historical_at else None
        # Validate operation time even for metadata-only commands.
        from quantpilot.governance.contracts import aware

        aware(at, "as_of")
        if historical is not None:
            aware(historical, "historical_at")
        result: dict[str, object] = {
            "schema": "quantpilot.governance-cli.v1",
            "command": args.command,
            "disclaimer": DISCLAIMER,
            "is_synthetic": True,
            "training_performed": False,
        }
        code = 0
        if args.command in ("sources", "permissions", "report"):
            result["sources"] = context.registry.records
            result["real_access_enabled"] = False
            result["unresolved_real_sources"] = (
                "AKShare software license does not grant Eastmoney data rights",
                "real news storage/training rights unverified",
                "historical receipt/revision evidence unverified",
            )
        elif args.command == "access":
            decision = evaluate_data_access(context, asset, use, at, historical_at=historical)
            result.update(asset_id=asset.asset_id, decision=decision)
            code = 0 if decision.allowed else 4
        elif args.command == "availability":
            snapshot = next(s for s in context.snapshots if s.snapshot_id == asset.snapshot_id)
            decision = evaluate_availability(snapshot, historical or at)
            result.update(snapshot=snapshot, decision=decision)
            code = 0 if decision.allowed else 4
        elif args.command == "snapshots":
            result["snapshots"] = validate_snapshot_chain(context.snapshots)
        elif args.command == "retention":
            policy = next(p for p in context.retention if p.policy_id == asset.retention_policy_id)
            decision = evaluate_retention(policy, at)
            result.update(policy=policy, decision=decision)
            code = 0 if decision.allowed else 4
        elif args.command == "counterexamples":
            result.update(counterexamples(demo, at))
            code = 0 if result["all_blocked"] else 4
        elif args.command == "demo":
            artifact = build_governed_fusion(
                demo.sources,
                demo.price_bindings,
                demo.information,
                demo.event_bindings,
                context,
                at,
            )
            result.update(
                dataset_hash=artifact.value.dataset_hash,
                lineage_hash=artifact.lineage.lineage_hash,
                rows=len(artifact.value.samples),
                artifacts=len(artifact.lineage.nodes),
            )
        else:
            built = build_governed_dataset(demo.sources, demo.price_bindings, context, at)
            if args.command == "lineage":
                decision = audit_lineage(built.lineage, context, built.artifact_id, use, at)
                result.update(lineage=built.lineage, decision=decision)
                code = 0 if decision.allowed else 4
            else:
                descendants = tuple(
                    n
                    for n in built.lineage.affected(asset.asset_id)
                    if n != "raw:" + asset.asset_id
                )
                result["preview"] = preview_deletion(asset.asset_id, descendants)
                result["derived_deletion_obligation"] = "requires_explicit_policy_review"
        print(json.dumps(json_value(result), ensure_ascii=True, sort_keys=True))
        return code
    except (DataValidationError, ValueError) as exc:
        print(json.dumps({"error": type(exc).__name__, "message": str(exc)}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
