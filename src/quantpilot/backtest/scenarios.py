"""Fixed synthetic comparisons, without tuning or real market data."""

from dataclasses import replace
from decimal import Decimal

from quantpilot.backtest.contracts import BacktestConfig, BacktestError, CostSpec, integer
from quantpilot.backtest.engine import BacktestResult, metrics, run_backtest
from quantpilot.backtest.predictions import PredictionSpec
from quantpilot.backtest.strategies import BuiltinStrategy
from quantpilot.research.contracts import ModelConfig, ModelKind, ResearchSource
from quantpilot.research.dataset import build_dataset
from quantpilot.research.runner import run_research
from quantpilot.research.splits import make_expanding_plan
from quantpilot.research.synthetic import synthetic_sources

SCENARIOS = (
    "up",
    "down",
    "noise",
    "high_cost",
    "slippage",
    "partial",
    "no_fill",
    "multi",
    "prediction",
)


def scenario_inputs(
    name: str, observations: int
) -> tuple[tuple[ResearchSource, ...], BacktestConfig]:
    """Price paths and execution capacity are separately explicit synthetic assumptions."""
    if name not in SCENARIOS:
        raise BacktestError("unknown synthetic scenario")
    integer(observations, "observations", 120, 500)
    sources = synthetic_sources(
        "noise", observations=observations, symbols=2 if name == "multi" else 1
    )
    if name in ("up", "down"):
        source = sources[0]
        bars = tuple(
            replace(
                bar,
                open=Decimal(1000 + (i if name == "up" else -i)),
                high=Decimal(1000 + (i if name == "up" else -i)),
                low=Decimal(1000 + (i if name == "up" else -i)),
                close=Decimal(1000 + (i if name == "up" else -i)),
            )
            for i, bar in enumerate(source.data.bars)
        )
        sources = (replace(source, data=replace(source.data, bars=bars)),)
    if name == "prediction":
        sources = synthetic_sources("rule", observations=observations)
    config = BacktestConfig()
    if name == "high_cost":
        config = replace(
            config,
            costs=replace(
                CostSpec(), commission_rate=Decimal(".05"), minimum_commission=Decimal("100.00")
            ),
        )
    elif name == "slippage":
        config = replace(config, costs=replace(CostSpec(), slippage_rate=Decimal(".05")))
    elif name in ("partial", "no_fill"):
        config = replace(config, default_capacity=10 if name == "partial" else 0)
    return sources, config


def run_scenario(
    name: str = "noise", *, observations: int = 180, lightgbm: bool = False
) -> tuple[BacktestResult, ...]:
    """Always report zero/hold baselines; prediction case adds a fixed threshold strategy."""
    if type(lightgbm) is not bool or (lightgbm and name != "prediction"):
        raise BacktestError("LightGBM is explicit and only used in prediction scenario")
    sources, config = scenario_inputs(name, observations)
    results = tuple(
        run_backtest(sources, BuiltinStrategy(kind), config) for kind in ("zero", "hold")
    )
    if name != "prediction":
        return results
    dataset = build_dataset(sources)
    plan = make_expanding_plan(
        dataset, train_dates=50, validation_dates=20, folds=2, test_dates=observations - 90
    )
    configs: tuple[ModelConfig, ...] = (ModelConfig(ModelKind.ZERO), ModelConfig(ModelKind.MEAN))
    if lightgbm:
        configs += (ModelConfig(ModelKind.LIGHTGBM),)
    summary = run_research(dataset, plan, configs)
    spec = PredictionSpec(
        dataset, plan, configs, summary, ModelKind.LIGHTGBM if lightgbm else ModelKind.MEAN
    )
    prediction = run_backtest(sources, BuiltinStrategy("prediction"), config, spec)
    return results + (prediction,)


def comparison(results: tuple[BacktestResult, ...]) -> list[dict[str, object]]:
    """Same-config baseline comparison, preserving losses and no-fill cases."""
    if len(results) not in (2, 3):
        raise BacktestError("comparison requires zero/hold and optional prediction")
    zero_equity = results[0].curve[-1].equity
    hold_equity = results[1].curve[-1].equity
    # All money values here have bounded cent precision; use the same independent context.
    from decimal import localcontext

    from quantpilot.indicators.precision import indicator_context

    with localcontext(indicator_context()):
        return [
            {
                "run_id": r.run_id,
                "input_hash": r.input_hash,
                "strategy_json": r.strategy_json,
                "research_run_id": r.research_run_id,
                "metrics": metrics(r),
                "equity_delta_vs_zero": str(r.curve[-1].equity - zero_equity),
                "equity_delta_vs_hold": str(r.curve[-1].equity - hold_equity),
            }
            for r in results
        ]
