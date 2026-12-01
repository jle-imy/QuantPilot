"""Record bounded synthetic M7 replay evidence in a new explicit project .tools directory."""

import argparse
from datetime import timedelta
from pathlib import Path

from quantpilot.backtest.engine import run_backtest
from quantpilot.data.contracts import DateRange
from quantpilot.information.aggregate import aggregate_information
from quantpilot.information.contracts import INFORMATION_DISCLAIMER
from quantpilot.information.research import build_information_dataset, build_information_fold
from quantpilot.information.store import information_as_of
from quantpilot.information.strategy import InformationStrategy, audit_information_backtest
from quantpilot.information.synthetic import SCENARIOS, synthetic_store
from quantpilot.research.contracts import DISCLAIMER, canonical_json
from quantpilot.research.dataset import build_dataset
from quantpilot.research.synthetic import synthetic_sources


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    output = args.output.resolve()
    tools = (root / ".tools").resolve()
    if not output.is_relative_to(tools) or output == tools or output.exists():
        parser.error("output must be a new directory strictly within project .tools")
    output.mkdir(parents=True, exist_ok=False)
    scenarios = []
    for name in SCENARIOS:
        store = synthetic_store(name)
        times = (store.events[0].received_at - timedelta(microseconds=1),) + tuple(
            event.received_at for event in store.events
        )
        states = tuple(
            aggregate_information(information_as_of(store, at), "000000.SH") for at in times
        )
        replay = tuple(
            aggregate_information(information_as_of(store, at), "000000.SH") for at in times
        )
        if states != replay:
            raise RuntimeError(f"nonreproducible information scenario {name}")
        record = {
            "scenario": name,
            "log_hash": store.log_hash,
            "exact_replay": True,
            "states": states,
        }
        (output / f"{name}.json").write_text(canonical_json(record), encoding="utf-8")
        scenarios.append(record)
    base = build_dataset(synthetic_sources(observations=80))
    store = synthetic_store("decision")
    dataset = build_information_dataset(base, store, window_seconds=30 * 86400)
    fold = build_information_fold(
        dataset,
        fold_id="synthetic-validation",
        role="validation",
        train_start=base.samples[0].feature_date,
        evaluation_range=DateRange(base.samples[50].feature_date, base.samples[69].feature_date),
    )
    prices = synthetic_sources("flat", observations=8)
    strategy = InformationStrategy(store, window_seconds=30 * 86400)
    result = run_backtest(prices, strategy)
    audit_information_backtest(result, prices, strategy)
    summary = {
        "schema": "quantpilot.m7-experiments.v1",
        "disclaimer": INFORMATION_DISCLAIMER,
        "research_disclaimer": DISCLAIMER,
        "scenarios": scenarios,
        "research": {
            "rows": len(dataset.rows),
            "columns": dataset.columns,
            "dataset_hash": dataset.dataset_hash,
            "training_hash": fold.training_hash,
            "training_rows": len(fold.training),
            "evaluation_rows": len(fold.evaluation),
            "training_performed": False,
        },
        "backtest": {
            "run_id": result.run_id,
            "event_hash": result.event_hash,
            "fills": len(result.fills),
            "final_cash": result.ledger.cash,
            "causal_replay": True,
        },
    }
    (output / "summary.json").write_text(canonical_json(summary), encoding="utf-8")
    print(
        f"Verified {len(scenarios)} synthetic timelines, M5 matrices/fold "
        f"and M6 causal replay: {output}"
    )


if __name__ == "__main__":
    main()
