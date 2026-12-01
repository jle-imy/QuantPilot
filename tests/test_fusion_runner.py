"""Paired result semantics, fixed final evaluation and independent metric references."""

from dataclasses import replace
from decimal import Decimal, localcontext

import pytest

from quantpilot.fusion.contracts import FusionError
from quantpilot.fusion.runner import audit_ablation, paired_metrics, run_ablation
from quantpilot.fusion.synthetic import synthetic_dataset
from quantpilot.research.contracts import ModelConfig, ModelKind, canonical_json
from quantpilot.research.models import evaluate
from quantpilot.research.splits import make_expanding_plan


@pytest.fixture(scope="module")
def experiment():
    data = synthetic_dataset("informative", observations=40, seed=137)
    plan = make_expanding_plan(
        data.information.base, train_dates=20, validation_dates=10, folds=1, test_dates=10
    )
    run = run_ablation(data, plan, config=ModelConfig(ModelKind.LIGHTGBM, seed=137, rounds=3))
    return data, plan, run


def test_paired_groups_share_every_prediction_identity_and_label(experiment):
    data, plan, run = experiment
    record = run.as_dict()
    assert record["test_evaluations_in_protocol"] == 1
    assert [fold["role"] for fold in record["folds"]] == ["validation", "test"]
    for fold in record["folds"]:
        for row in fold["predictions"]:
            assert set(row["predictions"]) == {"zero", "mean", "price", "information", "fusion"}
        assert all(
            item["metrics"]["count"] == fold["evaluation_count"]
            for name, item in fold["comparison"].items()
            if name != "fusion_minus_price"
        )
        assert fold["max_training_label_available_at"] < fold["fit_cutoff"]
    audit_ablation(data, plan, run)


@pytest.mark.parametrize("attack", ["prediction", "metric", "label", "omitted", "training_hash"])
def test_tampered_summary_rejected_even_with_recomputed_run_identity(experiment, attack):
    data, plan, run = experiment
    record = run.as_dict()
    record.pop("run_id")
    fold = record["folds"][0]
    if attack == "prediction":
        fold["predictions"][0]["predictions"]["fusion"] = "999"
    elif attack == "metric":
        record["validation_summary"]["fusion"]["metrics"]["mae"] = "0"
    elif attack == "label":
        fold["predictions"][0]["actual"] = "999"
    elif attack == "omitted":
        fold["predictions"].pop()
    else:
        fold["models"]["fusion"]["training_hash"] = "0" * 64
    altered = replace(run, record_json=canonical_json(record))
    assert altered.run_id != run.run_id
    with pytest.raises(FusionError, match="paired predictions"):
        audit_ablation(data, plan, altered)


def test_training_preprocessor_tampering_rejected(experiment):
    data, plan, run = experiment
    groups = list(run.models[0])
    name, model = groups[-1]
    wrong = replace(model.preprocessing, means=(Decimal(99),) + model.preprocessing.means[1:])
    groups[-1] = (name, replace(model, preprocessing=wrong))
    with pytest.raises(FusionError, match="only on training"):
        audit_ablation(data, plan, replace(run, models=(tuple(groups),) + run.models[1:]))


def test_independent_metrics_and_pooling_not_mean_of_fold_rmse():
    actual = (Decimal(1), Decimal(2), Decimal(3))
    predicted = (Decimal(1), Decimal(1), Decimal(5))
    metrics = evaluate(actual, predicted)
    assert metrics.mae == 1
    with localcontext() as context:
        context.prec = 34
        expected = (Decimal(5) / 3).sqrt()  # Hand errors (0,1,-2).
    assert metrics.rmse == expected
    comparison = paired_metrics(actual, {"zero": (Decimal(0),) * 3, "mean": predicted})
    assert Decimal(comparison["mean"]["delta_vs_zero"]["mae"]) == -1
    pooled = evaluate((Decimal(0),) * 3, (Decimal(0), Decimal(0), Decimal(3))).rmse
    assert pooled != Decimal("1.5")  # (fold RMSE 0 + fold RMSE 3)/2 is invalid pooling.


def test_validation_evaluated_before_final_fit_and_final_only_once(monkeypatch):
    import quantpilot.fusion.runner as runner

    data = synthetic_dataset("noise", observations=40, seed=138)
    plan = make_expanding_plan(
        data.information.base, train_dates=20, validation_dates=10, folds=1, test_dates=10
    )
    trace = []
    original_fit, original_record = runner.fit_fusion_model, runner._fold_record

    def fit(training, config):
        trace.append(("fit", training.fit_cutoff))
        return original_fit(training, config)

    def record(fold, models):
        trace.append(("evaluate", fold.base.role))
        return original_record(fold, models)

    monkeypatch.setattr(runner, "fit_fusion_model", fit)
    monkeypatch.setattr(runner, "_fold_record", record)
    run_ablation(data, plan, lightgbm=False)
    assert trace.index(("evaluate", "validation")) < trace.index(("fit", plan.test_range.start))
    assert trace.count(("evaluate", "test")) == 1
