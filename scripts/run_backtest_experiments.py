"""Write nine fixed synthetic scenarios and exact replays to a new project .tools directory."""

import argparse
from pathlib import Path

from quantpilot.backtest.contracts import BACKTEST_DISCLAIMER
from quantpilot.backtest.engine import run_backtest
from quantpilot.backtest.scenarios import SCENARIOS, comparison, run_scenario
from quantpilot.backtest.strategies import BuiltinStrategy
from quantpilot.research.contracts import DISCLAIMER, canonical_json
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
    records = []
    # Keep the original nine cases, and close the original acceptance gaps with existing paths.
    for name in (*SCENARIOS, "flat", "extreme"):
        if name in ("flat", "extreme"):
            sources = synthetic_sources(name, observations=180)
            results = tuple(
                run_backtest(sources, BuiltinStrategy(kind)) for kind in ("zero", "hold")
            )
            replay = tuple(
                run_backtest(sources, BuiltinStrategy(kind)) for kind in ("zero", "hold")
            )
        else:
            results = run_scenario(name, lightgbm=name == "prediction")
            replay = run_scenario(name, lightgbm=name == "prediction")
        if results != replay:
            raise RuntimeError(f"nonreproducible scenario {name}")
        (output / f"{name}.json").write_text(
            canonical_json([r.as_dict() for r in results]), encoding="utf-8"
        )
        records.append({"scenario": name, "exact_replay": True, "comparison": comparison(results)})
        print(f"{name}: exact replay passed")
    (output / "summary.json").write_text(
        canonical_json(
            {
                "disclaimer": DISCLAIMER,
                "backtest_disclaimer": BACKTEST_DISCLAIMER,
                "scenarios": records,
            }
        ),
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
