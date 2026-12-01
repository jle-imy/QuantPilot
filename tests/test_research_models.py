"""Independent numerical answers and hostile boundaries for fold-local model state."""

from dataclasses import FrozenInstanceError, replace
from datetime import date, timedelta
from decimal import Decimal, localcontext

import pytest

from quantpilot.research.contracts import (
    FeatureSpec,
    LabelSpec,
    ModelConfig,
    ModelKind,
    ResearchModelError,
    ResearchSample,
    ResearchValidationError,
    TrainingBatch,
)
from quantpilot.research.models import _float, evaluate, fit_model

D = Decimal
DEFAULT_VALUES = ((D(1), None), (D(3), None))
DEFAULT_LABELS = (D(1), D(3))


def batch(values=DEFAULT_VALUES, labels=DEFAULT_LABELS):
    start = date(2024, 1, 1)
    samples = tuple(
        ResearchSample(
            "000000.SH",
            start + timedelta(days=i),
            row,
            label,
            start + timedelta(days=i + 1),
            start + timedelta(days=i + 1),
            start + timedelta(days=i),
        )
        for i, (row, label) in enumerate(zip(values, labels, strict=True))
    )
    return TrainingBatch(
        samples, FeatureSpec(("ma5_ratio", "return1")), LabelSpec(1), date(2024, 2, 1)
    )


def test_zero_and_mean_known_answers_and_immutable_state():
    training = batch()
    zero = fit_model(training, ModelConfig(ModelKind.ZERO))
    mean = fit_model(training, ModelConfig(ModelKind.MEAN))
    future = ((None, D(1000000)), (D(0), None))
    assert zero.predict(future) == (D(0), D(0))
    assert mean.predict(future) == (D(2), D(2))
    assert mean.preprocessing.means == (D(2), D(0))
    assert mean.preprocessing.observed_counts == (2, 0)
    assert mean.preprocessing.all_missing == (False, True)
    assert mean.preprocessing.transform(future) == ((D(2), D(1000000)), (D(0), D(0)))
    assert mean.predict(()) == ()
    assert zero.model_hash != mean.model_hash
    assert mean.training_hash == training.training_hash
    assert mean.describe()["model_hash"] == mean.model_hash
    with pytest.raises(FrozenInstanceError):
        mean.constant = D(999)


def test_new_fold_refits_statistics_and_does_not_mutate_earlier_fold():
    first = fit_model(batch(), ModelConfig(ModelKind.MEAN))
    identity = first.model_hash
    second = fit_model(
        batch(((D(100), D(20)), (D(200), D(40))), (D(50), D(70))), ModelConfig(ModelKind.MEAN)
    )
    assert second.preprocessing.means == (D(150), D(30))
    assert second.predict(((None, None),)) == (D(60),)
    assert first.predict(((D("1e100"), D("-1e100")),)) == (D(2),)
    assert first.model_hash == identity
    assert first.preprocessing.means == (D(2), D(0))
    assert fit_model(batch(), ModelConfig(ModelKind.MEAN)) == first


def test_metrics_independent_known_answer_and_ambient_context():
    expected_root = D("1.290994448735805628393088466594133")
    with localcontext() as context:
        context.prec = 2
        result = evaluate((D(1), D(2), D(3)), (D(1), D(1), D(5)))
        model = fit_model(batch(), ModelConfig(ModelKind.MEAN))
        assert context.prec == 2
    assert result.count == 3 and result.mae == D(1)
    assert abs(result.rmse - expected_root) < D("1e-32")
    assert model.preprocessing.means == (D(2), D(0))
    assert evaluate((D(0),), (D(0),)).rmse == 0


@pytest.mark.parametrize(
    "actual,predicted",
    [((), ()), ((D(1),), ()), ((D("NaN"),), (D(1),)), ((1,), (D(1),)), ([D(1)], (D(1),))],
)
def test_bad_metrics_are_explicit(actual, predicted):
    with pytest.raises(ResearchValidationError):
        evaluate(actual, predicted)


@pytest.mark.parametrize(
    "rows",
    [((D(1),),), ((D(1), D(2), D(3)),), ((D("Infinity"), None),), ((1, None),), [[D(1), None]]],
)
def test_predict_and_transform_reject_bad_features(rows):
    model = fit_model(batch(), ModelConfig())
    with pytest.raises(ResearchValidationError):
        model.predict(rows)
    with pytest.raises(ResearchValidationError):
        model.preprocessing.transform(rows)


def test_fit_revalidates_tampered_frozen_training_and_config():
    training = batch()
    object.__setattr__(training.samples[-1], "label_available_at", training.fit_cutoff)
    object.__setattr__(training.samples[-1], "label_end", training.fit_cutoff)
    with pytest.raises(ResearchValidationError, match="unavailable"):
        fit_model(training, ModelConfig())
    config = ModelConfig()
    object.__setattr__(config, "threads", 8)
    with pytest.raises(ResearchValidationError, match="threads"):
        fit_model(batch(), config)
    with pytest.raises(ResearchValidationError):
        fit_model(None, ModelConfig())


def test_single_row_missing_zero_and_decimal_range_failures():
    model = fit_model(batch(((None, D(0)),), (D(0),)), ModelConfig(ModelKind.MEAN))
    assert model.preprocessing.means == (D(0), D(0))
    assert model.predict(((None, None),)) == (D(0),)
    with pytest.raises(ResearchModelError) as caught:
        fit_model(batch(((D("9e999999"), None), (D("9e999999"), None))), ModelConfig())
    assert caught.value.__cause__ is not None
    with pytest.raises(ResearchModelError) as caught:
        evaluate((D("9e999999"),), (D("-9e999999"),))
    assert caught.value.__cause__ is not None


@pytest.mark.parametrize("value", [D("1e1000"), D("1e-1000"), D("NaN"), D("Infinity")])
def test_ml_float_boundary_rejects_overflow_underflow_nonfinite(value):
    with pytest.raises(ResearchModelError):
        _float(value)


def test_float_boundary_preserves_zero_and_regular_values():
    assert _float(D(0)) == 0.0 and _float(D("-0.25")) == -0.25
    training = batch()
    reordered = replace(training, feature_spec=FeatureSpec(("return1", "ma5_ratio")))
    assert (
        fit_model(training, ModelConfig()).model_hash
        != fit_model(reordered, ModelConfig()).model_hash
    )
