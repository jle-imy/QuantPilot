"""Fixed, bounded synthetic protocol; full records stay in a fresh ignored project directory."""

import json
import time
from pathlib import Path
from uuid import uuid4

from quantpilot.research.contracts import DISCLAIMER, LabelSpec, ModelConfig, ModelKind
from quantpilot.research.dataset import build_dataset
from quantpilot.research.runner import run_research
from quantpilot.research.splits import make_expanding_plan
from quantpilot.research.synthetic import synthetic_sources


def main() -> None:
    """Run declared cases without parameter search; retain every fold, result and hash."""
    output = Path(__file__).resolve().parents[1] / ".tools" / f"m5-experiments-{uuid4().hex}"
    output.mkdir(parents=True, exist_ok=False)
    configs = (
        ModelConfig(ModelKind.ZERO),
        ModelConfig(ModelKind.MEAN),
        ModelConfig(ModelKind.LIGHTGBM),
    )
    cases = [(pattern, 5) for pattern in ("noise", "rule", "regime", "flat", "extreme")]
    cases += [("rule", 1), ("rule", 10)]
    compact: list[dict[str, object]] = []
    for pattern, horizon in cases:
        started = time.perf_counter()
        dataset = build_dataset(
            synthetic_sources(pattern, observations=360), label_spec=LabelSpec(horizon)
        )
        built = time.perf_counter()
        # Fixed protocol uses every date, with three 40-date validation windows and final 60.
        plan = make_expanding_plan(
            dataset, train_dates=180, validation_dates=40, folds=3, test_dates=60
        )
        result = run_research(dataset, plan, configs)
        finished = time.perf_counter()
        repeated = run_research(dataset, plan, configs)
        assert result.record_json == repeated.record_json, "same environment replay differs"
        record = result.as_dict()
        path = output / f"{pattern}-h{horizon}.json"
        path.write_text(
            json.dumps(record, indent=2, sort_keys=True, ensure_ascii=True) + "\n", encoding="utf-8"
        )
        compact.append(
            {
                "pattern": pattern,
                "horizon": horizon,
                "observations": 360,
                "dataset_hash": dataset.dataset_hash,
                "run_id": result.run_id,
                "build_seconds": round(built - started, 6),
                "run_seconds": round(finished - built, 6),
                "exact_replay": True,
                "validation": record["validation_aggregate"],
                "final_test": record["final_test"],
                "folds": [
                    {
                        key: fold[key]
                        for key in (
                            "fold_id",
                            "fit_cutoff",
                            "max_training_label_available_at",
                            "train_count",
                            "evaluation_count",
                            "training_hash",
                            "comparison",
                        )
                    }
                    | {"model_hashes": [model["fit"]["model_hash"] for model in fold["models"]]}
                    for fold in json.loads(result.record_json)["folds"]
                ],
            }
        )
        print(f"{pattern} h={horizon}: {result.run_id}; exact replay; {finished - built:.3f}s")
    summary = {"disclaimer": DISCLAIMER, "output_directory": str(output), "cases": compact}
    summary_path = output / "summary.json"
    summary_path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"Experiment summary: {summary_path}")


if __name__ == "__main__":
    main()
