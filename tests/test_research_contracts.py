"""Independent boundary and synthetic-input checks; no optional ML import required."""

from dataclasses import FrozenInstanceError, replace
from datetime import date, datetime
from decimal import Decimal, localcontext

import pytest

from quantpilot.data.contracts import DailyBarsResult, DateRange
from quantpilot.research.contracts import (
    FeatureSpec,
    LabelSpec,
    ModelConfig,
    ModelKind,
    ResearchSample,
    ResearchSource,
    ResearchValidationError,
    SplitPlan,
    canonical_json,
)
from quantpilot.research.synthetic import synthetic_sources


@pytest.mark.parametrize(
    "columns", [("future_return",), ("label",), ("rsi14", "rsi14"), (), ["rsi14"]]
)
def test_unapproved_features_rejected(columns):
    with pytest.raises(ResearchValidationError):
        FeatureSpec(columns)


@pytest.mark.parametrize("horizon", [0, -1, 101, True, 1.5])
def test_horizon_bounds(horizon):
    with pytest.raises(ResearchValidationError):
        LabelSpec(horizon)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"threads": 2},
        {"rounds": 201},
        {"seed": True},
        {"learning_rate": float("nan")},
        {"num_leaves": 17},
        {"max_depth": 0},
        {"kind": "lightgbm"},
    ],
)
def test_resource_and_model_configuration_bounds(kwargs):
    with pytest.raises(ResearchValidationError):
        ModelConfig(**kwargs)


def test_only_synthetic_sources():
    source = synthetic_sources(observations=2)[0]
    with pytest.raises(ResearchValidationError, match="synthetic"):
        ResearchSource(replace(source.data, is_synthetic=False))
    with pytest.raises(ResearchValidationError, match="observations"):
        ResearchSource(DailyBarsResult(source.data.request, (), "empty", True))
    assert ModelConfig(ModelKind.LIGHTGBM).threads == 1


def test_row_boundaries_and_mask():
    row = ResearchSample(
        "000000.SH",
        date(2020, 1, 1),
        (Decimal(0), None),
        Decimal("0.1"),
        date(2020, 1, 3),
        date(2020, 1, 3),
        date(2020, 1, 1),
    )
    assert row.feature_defined_mask == (True, False)
    assert row.label_start == date(2020, 1, 1)
    for kwargs in (
        {"feature_latest_date": date(2020, 1, 2)},
        {"label_end": date(2020, 1, 1)},
        {"label": None},
        {"label_available_at": None},
        {"feature_date": datetime(2020, 1, 1)},
        {"feature_values": (float("inf"),)},
        {"decision_rule": "before_close"},
    ):
        with pytest.raises(ResearchValidationError):
            replace(row, **kwargs)
    with pytest.raises(FrozenInstanceError):
        row.symbol = "000001.SZ"


def test_overlapping_or_reversed_plan_rejected():
    train = date(2020, 1, 1)
    window = DateRange(date(2020, 2, 1), date(2020, 3, 1))
    with pytest.raises(ResearchValidationError):
        SplitPlan(train, (window,), window)


@pytest.mark.parametrize("pattern", ["noise", "rule", "regime", "flat", "extreme"])
def test_synthetic_prefix_determinism_and_context(pattern):
    full = synthetic_sources(pattern, observations=160, symbols=2)
    with localcontext() as context:
        context.prec = 4
        prefix = synthetic_sources(pattern, observations=50, symbols=2)
    assert all(p.data.bars == f.data.bars[:50] for p, f in zip(prefix, full, strict=True))
    assert full == synthetic_sources(pattern, observations=160, symbols=2)
    assert all(s.data.is_synthetic and s.provenance.observed_at is None for s in full)
    assert full[0].data.bars[5].trade_date != full[1].data.bars[5].trade_date


@pytest.mark.parametrize(
    "kwargs",
    [
        {"pattern": "real"},
        {"observations": 0},
        {"observations": 5001},
        {"observations": True},
        {"seed": -1},
        {"symbols": 3},
    ],
)
def test_synthetic_rejects_unbounded_input(kwargs):
    with pytest.raises(ResearchValidationError):
        synthetic_sources(**kwargs)


def test_serialization_preserves_scale_and_rejects_nonfinite():
    assert canonical_json(Decimal("1.00")) != canonical_json(Decimal("1.0"))
    for value in (Decimal("NaN"), float("inf"), {1: "bad"}, object()):
        with pytest.raises(ResearchValidationError):
            canonical_json(value)
