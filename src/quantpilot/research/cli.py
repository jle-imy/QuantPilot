"""Explicit offline research module CLI; baseline-only unless LightGBM is requested."""

import argparse
import json
import sys

from quantpilot.errors import QuantPilotError
from quantpilot.research.contracts import (
    DISCLAIMER,
    FeatureSpec,
    LabelSpec,
    ModelConfig,
    ModelKind,
    ResearchModelError,
    json_value,
)
from quantpilot.research.dataset import audit_dataset, build_dataset
from quantpilot.research.runner import run_research
from quantpilot.research.splits import make_expanding_plan
from quantpilot.research.synthetic import PATTERNS, synthetic_sources


def main(argv: list[str] | None = None) -> int:
    """Print a complete synthetic audit/run summary; never persist data or touch a cache."""
    parser = argparse.ArgumentParser(description=DISCLAIMER)
    parser.add_argument("action", choices=("audit", "run"))
    parser.add_argument("--pattern", choices=PATTERNS, default="noise")
    parser.add_argument("--observations", type=int, default=360)
    parser.add_argument("--symbols", type=int, default=1)
    parser.add_argument("--horizon", type=int, default=5)
    parser.add_argument("--seed", type=int, default=20261113)
    parser.add_argument("--train-dates", type=int, default=120)
    parser.add_argument("--validation-dates", type=int, default=40)
    parser.add_argument("--folds", type=int, default=3)
    parser.add_argument("--test-dates", type=int, default=60)
    parser.add_argument(
        "--lightgbm", action="store_true", help="explicit bounded CPU ML experiment"
    )
    args = parser.parse_args(argv)
    if args.action == "audit" and args.lightgbm:
        parser.error("--lightgbm is only meaningful for run")
    try:
        sources = synthetic_sources(
            args.pattern, observations=args.observations, seed=args.seed, symbols=args.symbols
        )
        dataset = build_dataset(sources, FeatureSpec(), LabelSpec(args.horizon))
        audit_dataset(dataset)
        plan = make_expanding_plan(
            dataset,
            train_dates=args.train_dates,
            validation_dates=args.validation_dates,
            folds=args.folds,
            test_dates=args.test_dates,
        )
        result: dict[str, object]
        if args.action == "audit":
            result = {
                "disclaimer": DISCLAIMER,
                "dataset_hash": dataset.dataset_hash,
                "manifest": dataset.manifest,
                "sample_count": len(dataset.samples),
                "defined_label_count": sum(s.label is not None for s in dataset.samples),
                "plan": json_value(plan),
                "source_derived_audit_passed": True,
            }
        else:
            configs: tuple[ModelConfig, ...] = (
                ModelConfig(ModelKind.ZERO, seed=args.seed),
                ModelConfig(ModelKind.MEAN, seed=args.seed),
            )
            if args.lightgbm:
                configs += (ModelConfig(ModelKind.LIGHTGBM, seed=args.seed),)
            result = run_research(dataset, plan, configs).as_dict()
        print(json.dumps(result, ensure_ascii=True, allow_nan=False, sort_keys=True, indent=2))
        return 0
    except ResearchModelError as exc:
        print(f"Research model error: {exc}", file=sys.stderr)
        return 8
    except QuantPilotError as exc:
        print(f"Research validation error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
