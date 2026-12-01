"""Real optional CPU adapter tests: no mock model replaces fitting or prediction."""

from dataclasses import replace
from decimal import Decimal

import pytest

from quantpilot.research import models
from quantpilot.research.contracts import ModelConfig, ModelKind, ResearchModelError
from quantpilot.research.dataset import build_dataset
from quantpilot.research.splits import build_fold, make_expanding_plan
from quantpilot.research.synthetic import synthetic_sources


def fold():
    dataset = build_dataset(synthetic_sources("rule", observations=160))
    plan = make_expanding_plan(dataset, train_dates=90, validation_dates=30, folds=1, test_dates=40)
    return build_fold(
        dataset,
        fold_id="actual-cpu",
        role="validation",
        train_start=plan.train_start,
        evaluation_range=plan.validation_ranges[0],
    )


def test_real_cpu_fit_fixed_seed_and_model_text_reconstruction(monkeypatch):
    import lightgbm

    partition = fold()
    observed = []
    actual_train = lightgbm.train

    def checked_train(params, train_set, **kwargs):
        assert "valid_sets" not in kwargs and "callbacks" not in kwargs
        assert params["device_type"] == "cpu" and params["num_threads"] == 1
        assert params["deterministic"] is True and params["force_col_wise"] is True
        observed.append(kwargs["num_boost_round"])
        return actual_train(params, train_set, **kwargs)

    monkeypatch.setattr(lightgbm, "train", checked_train)
    config = ModelConfig(ModelKind.LIGHTGBM)
    first = models.fit_model(partition.training, config)
    second = models.fit_model(partition.training, config)
    rows = tuple(s.feature_values for s in partition.evaluation)
    assert first.model_text and first.model_hash == second.model_hash
    assert first.predict(rows) == second.predict(rows)
    assert observed == [40, 40]
    assert len(first.predict(rows)) == len(partition.evaluation)
    assert len(set(first.predict(rows))) > 1
    assert first.predict(()) == ()
    assert dict(first.software_versions)["lightgbm"] == "4.7.0"
    assert first.describe()["native_parameters"]["max_depth"] == 4


def test_optional_dependency_failure_is_explicit_and_keeps_cause(monkeypatch):
    real_import = models.importlib.import_module

    def unavailable(name):
        if name == "lightgbm":
            raise ImportError("deliberately absent optional dependency")
        return real_import(name)

    monkeypatch.setattr(models.importlib, "import_module", unavailable)
    with pytest.raises(ResearchModelError, match="requirements-ml.lock") as caught:
        models.fit_model(fold().training, ModelConfig(ModelKind.LIGHTGBM))
    assert isinstance(caught.value.__cause__, ImportError)
    assert models.fit_model(fold().training, ModelConfig(ModelKind.ZERO)).constant == 0


@pytest.mark.parametrize("value", [Decimal("1e1000"), Decimal("1e-1000")])
def test_actual_adapter_rejects_out_of_float_range_training_and_prediction(value):
    partition = fold()
    model = models.fit_model(partition.training, ModelConfig(ModelKind.LIGHTGBM))
    row = partition.training.samples[0]
    changed = replace(row, feature_values=(value, *row.feature_values[1:]))
    batch = replace(partition.training, samples=(changed, *partition.training.samples[1:]))
    with pytest.raises(ResearchModelError):
        models.fit_model(batch, ModelConfig(ModelKind.LIGHTGBM))
    with pytest.raises(ResearchModelError):
        model.predict((changed.feature_values,))


def test_predict_future_values_cannot_update_fitted_statistics():
    partition = fold()
    model = models.fit_model(partition.training, ModelConfig(ModelKind.LIGHTGBM))
    before = model.describe()
    model.predict(((None,) * 7, (Decimal("1e40"),) * 7))
    assert model.describe() == before
    assert model.preprocessing.observed_counts[-2] < len(partition.training.samples)
