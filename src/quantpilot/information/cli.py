"""Offline in-memory synthetic information examples; stable JSON and no persistence flags."""

import argparse
import sys
from collections.abc import Sequence
from datetime import datetime, timedelta

from quantpilot.errors import DataValidationError
from quantpilot.information.aggregate import aggregate_information
from quantpilot.information.contracts import INFORMATION_DISCLAIMER, SYNTHETIC_SYMBOLS
from quantpilot.information.store import information_as_of
from quantpilot.information.synthetic import SCENARIOS, instant, synthetic_store
from quantpilot.research.contracts import DISCLAIMER, canonical_json


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=INFORMATION_DISCLAIMER)
    parser.add_argument("command", choices=("query", "replay", "research", "backtest"))
    parser.add_argument("--scenario", choices=SCENARIOS, default="timeline")
    parser.add_argument("--as-of", default=instant(minute=11).isoformat())
    parser.add_argument("--symbol", choices=SYNTHETIC_SYMBOLS, default="000000.SH")
    parser.add_argument("--window-hours", type=int, default=24)
    args = parser.parse_args(argv)
    try:
        if not 1 <= args.window_hours <= 366 * 24:
            raise DataValidationError("window hours must be in 1..8784")
        at = datetime.fromisoformat(args.as_of)
        store = synthetic_store(args.scenario)
        snapshot = information_as_of(store, at)
        report: dict[str, object] = {
            "schema": "quantpilot.information-cli.v1",
            "is_synthetic": True,
            "disclaimer": INFORMATION_DISCLAIMER,
            "research_disclaimer": DISCLAIMER,
            "scenario": args.scenario,
            "command": args.command,
            "log_hash": store.log_hash,
        }
        window = timedelta(hours=args.window_hours)
        if args.command == "query":
            report["snapshot"] = snapshot
            report["features"] = aggregate_information(snapshot, args.symbol, window)
        elif args.command == "replay":
            report["states"] = tuple(
                aggregate_information(
                    information_as_of(store, event.received_at), args.symbol, window
                )
                for event in store.events
            )
        elif args.command == "research":
            from quantpilot.data.contracts import DateRange
            from quantpilot.information.research import (
                build_information_dataset,
                build_information_fold,
            )
            from quantpilot.research.dataset import build_dataset
            from quantpilot.research.synthetic import synthetic_sources

            base = build_dataset(synthetic_sources(observations=80))
            dataset = build_information_dataset(
                base, store, window_seconds=args.window_hours * 3600
            )
            fold = build_information_fold(
                dataset,
                fold_id="synthetic-validation",
                role="validation",
                train_start=base.samples[0].feature_date,
                evaluation_range=DateRange(
                    base.samples[50].feature_date, base.samples[69].feature_date
                ),
            )
            report.update(
                {
                    "dataset_hash": dataset.dataset_hash,
                    "columns": dataset.columns,
                    "row_count": len(dataset.rows),
                    "training_hash": fold.training_hash,
                    "training_rows": len(fold.training),
                    "evaluation_rows": len(fold.evaluation),
                    "training_performed": False,
                }
            )
        else:
            from quantpilot.backtest.engine import run_backtest
            from quantpilot.information.strategy import (
                InformationStrategy,
                audit_information_backtest,
            )
            from quantpilot.research.synthetic import synthetic_sources

            sources = synthetic_sources(observations=8)
            strategy = InformationStrategy(store, window_seconds=args.window_hours * 3600)
            result = run_backtest(sources, strategy)
            audit_information_backtest(result, sources, strategy)
            report["backtest"] = result.as_dict()
        print(canonical_json(report))
        return 0
    except (DataValidationError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
