"""End-to-end baselines, fixed final holdout and causal state isolation."""

import json
import subprocess
import sys
from dataclasses import replace
from decimal import Decimal

import pytest

from quantpilot.research import runner
from quantpilot.research.contracts import (
    ModelConfig,
    ModelKind,
    ResearchValidationError,
    content_hash,
)
from quantpilot.research.dataset import build_dataset
from quantpilot.research.models import evaluate
from quantpilot.research.splits import make_expanding_plan
from quantpilot.research.synthetic import synthetic_sources


def setup_run():
    dataset = build_dataset(synthetic_sources("rule", observations=120))
    plan = make_expanding_plan(dataset, train_dates=50, validation_dates=20, folds=2, test_dates=30)
    return dataset, plan


def test_baseline_run_records_all_folds_and_independent_aggregate():
    dataset, plan = setup_run()
    run = runner.run_research(dataset, plan)
    record = run.as_dict()
    assert record["run_id"] == content_hash(json.loads(run.record_json))
    assert run == runner.run_research(dataset, plan)
    assert [f["role"] for f in record["folds"]] == ["validation", "validation", "test"]
    for kind_index, kind in enumerate(("zero", "mean")):
        rows = [r for f in record["folds"][:-1] for r in f["models"][kind_index]["predictions"]]
        metric = evaluate(
            tuple(Decimal(r["actual"]) for r in rows), tuple(Decimal(r["predicted"]) for r in rows)
        )
        assert record["validation_aggregate"][kind]["metrics"]["rmse"] == str(metric.rmse)
    record["folds"].clear()
    assert len(run.as_dict()["folds"]) == 3


def test_future_holdout_perturbation_cannot_change_earlier_fits_or_predictions():
    dataset, plan = setup_run()
    source = dataset.sources[0]
    cutoff = plan.test_range.start
    bars = tuple(
        replace(b, open=b.open * 2, high=b.high * 2, low=b.low * 2, close=b.close * 2)
        if b.trade_date >= cutoff
        else b
        for b in source.data.bars
    )
    changed = build_dataset((replace(source, data=replace(source.data, bars=bars)),))
    assert changed.dataset_hash != dataset.dataset_hash
    before = runner.run_research(dataset, plan).as_dict()
    after = runner.run_research(changed, plan).as_dict()
    assert before["folds"][:-1] == after["folds"][:-1]
    assert before["folds"][-1]["training_hash"] == after["folds"][-1]["training_hash"]


def test_fits_receive_only_training_and_new_state_each_fold(monkeypatch):
    dataset, plan = setup_run()
    original = runner.fit_model
    states = []

    def observe(training, config):
        assert all(s.label_available_at < training.fit_cutoff for s in training.samples)
        result = original(training, config)
        states.append(result)
        return result

    monkeypatch.setattr(runner, "fit_model", observe)
    runner.run_research(dataset, plan)
    assert len(states) == 6
    assert len({id(s.preprocessing) for s in states}) == 6
    assert [s.config.kind for s in states] == [ModelKind.ZERO, ModelKind.MEAN] * 3


def test_test_cannot_be_passed_for_early_stopping_or_parameter_selection():
    dataset, plan = setup_run()
    with pytest.raises(TypeError):
        runner.run_research(dataset, plan, test_for_early_stopping=True)
    with pytest.raises(ResearchValidationError):
        runner.run_research(dataset, plan, (ModelConfig(ModelKind.MEAN),))
    with pytest.raises(ResearchValidationError):
        runner.run_research(dataset, replace(plan, validation_ranges=(plan.test_range,)))


def test_cli_baseline_is_offline_and_failures_have_no_success_payload(tmp_path):
    command = [sys.executable, "-m", "quantpilot.research.cli"]
    arguments = [
        "--observations",
        "120",
        "--train-dates",
        "50",
        "--validation-dates",
        "20",
        "--folds",
        "2",
        "--test-dates",
        "30",
    ]
    result = subprocess.run(
        command + ["run", *arguments],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["is_synthetic"] is True
    assert list(tmp_path.iterdir()) == []
    bad = subprocess.run(
        command + ["run", "--horizon", "0"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert bad.returncode == 2 and not bad.stdout
    assert "Research validation error" in bad.stderr
