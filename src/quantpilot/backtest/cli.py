"""Explicit offline simulation CLI; JSON stdout only, no implicit persistence."""

import argparse
import sys
from collections.abc import Sequence

from quantpilot.backtest.contracts import BACKTEST_DISCLAIMER
from quantpilot.backtest.scenarios import SCENARIOS, comparison, run_scenario
from quantpilot.errors import DataValidationError
from quantpilot.research.contracts import DISCLAIMER, ResearchModelError, canonical_json, json_value


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="QuantPilot synthetic backtest research only")
    parser.add_argument("command", choices=("run",))
    parser.add_argument("--scenario", choices=SCENARIOS, default="noise")
    parser.add_argument("--observations", type=int, default=180)
    parser.add_argument(
        "--lightgbm", action="store_true", help="explicit prediction scenario CPU ML"
    )
    parser.add_argument(
        "--details", action="store_true", help="include complete event/ledger records"
    )
    args = parser.parse_args(argv)
    try:
        results = run_scenario(
            args.scenario, observations=args.observations, lightgbm=args.lightgbm
        )
        record: dict[str, object] = {
            "schema": "quantpilot.backtest-comparison.v1",
            "disclaimer": DISCLAIMER,
            "backtest_disclaimer": BACKTEST_DISCLAIMER,
            "is_synthetic": True,
            "scenario": args.scenario,
            "observations": args.observations,
            "config": json_value(results[0].config),
            "comparison": comparison(results),
            "limitations": results[0].as_dict()["limitations"],
        }
        if args.details:
            record["runs"] = [r.as_dict() for r in results]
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
