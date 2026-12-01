"""Explicit synthetic fusion research with schema-only default and JSON stdout."""

import argparse
import sys
from collections.abc import Sequence

from quantpilot.errors import DataValidationError
from quantpilot.fusion.contracts import DISCLAIMER, MODES, schema_for
from quantpilot.fusion.dataset import audit_fusion_dataset
from quantpilot.fusion.runner import run_ablation
from quantpilot.fusion.synthetic import SCENARIOS, synthetic_dataset
from quantpilot.research.contracts import ModelConfig, ModelKind, ResearchModelError, canonical_json
from quantpilot.research.splits import make_expanding_plan


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=DISCLAIMER)
    parser.add_argument(
        "command", choices=("schemas", "dataset", "audit", "run"), nargs="?", default="schemas"
    )
    parser.add_argument("--scenario", choices=SCENARIOS, default="noise")
    parser.add_argument("--observations", type=int, default=360)
    parser.add_argument("--seed", type=int, default=20261114)
    parser.add_argument("--train-dates", type=int, default=180)
    parser.add_argument("--validation-dates", type=int, default=40)
    parser.add_argument("--folds", type=int, default=3)
    parser.add_argument("--test-dates", type=int, default=60)
    parser.add_argument("--models", choices=("baselines", "lightgbm"))
    parser.add_argument("--rounds", type=int, default=40)
    parser.add_argument("--diagnostics", action="store_true")
    args = parser.parse_args(argv)
    if args.command == "run" and args.models is None:
        parser.error("run requires explicit --models baselines or --models lightgbm")
    try:
        if args.command == "schemas":
            print(
                canonical_json(
                    {"disclaimer": DISCLAIMER, "schemas": tuple(schema_for(m) for m in MODES)}
                )
            )
            return 0
        config = ModelConfig(ModelKind.LIGHTGBM, seed=args.seed, rounds=args.rounds)
        data = synthetic_dataset(args.scenario, observations=args.observations, seed=args.seed)
        record: dict[str, object] = {
            "schema": "quantpilot.fusion-cli.v1",
            "disclaimer": DISCLAIMER,
            "is_synthetic": True,
            "scenario": args.scenario,
            "dataset_hash": data.dataset_hash,
            "common_rows": len(data.samples),
        }
        if args.command == "audit":
            audit_fusion_dataset(data)
            record["source_audit"] = "passed"
        if args.command == "run":
            plan = make_expanding_plan(
                data.information.base,
                train_dates=args.train_dates,
                validation_dates=args.validation_dates,
                folds=args.folds,
                test_dates=args.test_dates,
            )
            run = run_ablation(data, plan, config=config, lightgbm=args.models == "lightgbm")
            record["research"] = run.as_dict()
            if args.diagnostics:
                record["training_seconds"] = run.training_seconds
        print(canonical_json(record))
        return 0
    except ResearchModelError as exc:
        print(str(exc), file=sys.stderr)
        return 8
    except DataValidationError as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
