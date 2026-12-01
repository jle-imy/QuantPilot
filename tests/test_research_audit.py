"""Dedicated counterexample audit, based on Sol B's independent pre-implementation review."""

import json
import subprocess
import sys
from dataclasses import replace
from decimal import Decimal

import pytest

from quantpilot.research.contracts import (
    ModelConfig,
    ModelKind,
    ResearchValidationError,
    TrainingBatch,
)
from quantpilot.research.dataset import audit_dataset, build_dataset
from quantpilot.research.models import fit_model
from quantpilot.research.runner import run_research
from quantpilot.research.splits import build_fold, make_expanding_plan
from quantpilot.research.synthetic import synthetic_sources


def setup_data(count=160):
    dataset = build_dataset(synthetic_sources("noise", observations=count, symbols=2))
    plan = make_expanding_plan(
        dataset, train_dates=100, validation_dates=40, folds=2, test_dates=40
    )
    return dataset, plan


def test_future_label_disguised_as_approved_feature_is_rejected_by_reconstruction():
    dataset, _ = setup_data()
    row = dataset.samples[60]
    forged = replace(row, feature_values=(row.label, *row.feature_values[1:]))
    dataset = replace(dataset, samples=(*dataset.samples[:60], forged, *dataset.samples[61:]))
    with pytest.raises(ResearchValidationError, match="source-derived"):
        audit_dataset(dataset)


def test_swapping_multisecurity_label_with_plausible_dates_is_rejected():
    dataset, _ = setup_data()
    index = 70
    row = dataset.samples[index]
    other = next(
        s for s in dataset.samples[index:] if s.symbol != row.symbol and s.label is not None
    )
    changed = replace(row, label=other.label)
    bad = replace(
        dataset, samples=(*dataset.samples[:index], changed, *dataset.samples[index + 1 :])
    )
    with pytest.raises(ResearchValidationError):
        audit_dataset(bad)


def test_all_data_standardization_or_external_imputer_cannot_enter_fit_api():
    dataset, plan = setup_data()
    fold = build_fold(
        dataset,
        fold_id="audit",
        role="validation",
        train_start=plan.train_start,
        evaluation_range=plan.validation_ranges[0],
    )
    with pytest.raises(TypeError):
        fit_model(fold.training, ModelConfig(), preprocessing=(Decimal(999),) * 7)
    full = tuple(s for s in dataset.samples if s.label is not None)
    with pytest.raises(ResearchValidationError):
        TrainingBatch(full, dataset.feature_spec, dataset.label_spec, fold.training.fit_cutoff)


def test_actual_lightgbm_earlier_models_survive_future_append_and_holdout_shock():
    dataset, plan = setup_data()
    configs = (
        ModelConfig(ModelKind.ZERO),
        ModelConfig(ModelKind.MEAN),
        ModelConfig(ModelKind.LIGHTGBM),
    )
    base = run_research(dataset, plan, configs).as_dict()
    extended, _ = setup_data(190)
    added = run_research(extended, plan, configs).as_dict()
    assert base["dataset_hash"] != added["dataset_hash"]
    assert base["folds"] == added["folds"]
    changed_sources = []
    for source in dataset.sources:
        bars = tuple(
            replace(bar, open=bar.open * 3, high=bar.high * 3, low=bar.low * 3, close=bar.close * 3)
            if bar.trade_date >= plan.test_range.start
            else bar
            for bar in source.data.bars
        )
        changed_sources.append(replace(source, data=replace(source.data, bars=bars)))
    changed = run_research(build_dataset(tuple(changed_sources)), plan, configs).as_dict()
    assert base["folds"][:-1] == changed["folds"][:-1]
    for original, shocked in zip(
        base["folds"][-1]["models"], changed["folds"][-1]["models"], strict=True
    ):
        assert original["fit"] == shocked["fit"]


def test_imports_and_baseline_cli_do_not_load_optional_ml_or_attempt_network(tmp_path):
    code = """
import json, socket, sys
def forbidden(*args, **kwargs):
    raise AssertionError("network attempted")
socket.create_connection = forbidden
from quantpilot.research.cli import main
assert main(["run", "--observations", "120", "--train-dates", "50",
             "--validation-dates", "20", "--folds", "2", "--test-dates", "30"]) == 0
assert not {"lightgbm", "scipy", "numpy", "pandas", "streamlit"}.intersection(sys.modules)
"""
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["is_synthetic"] is True
    assert not list(tmp_path.iterdir())
