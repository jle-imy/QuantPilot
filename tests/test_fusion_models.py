"""Actual native CPU fits, missing-state identity and hostile model boundaries."""

from dataclasses import replace
from datetime import timedelta
from decimal import Decimal, Inexact, localcontext

import pytest

from quantpilot.fusion.contracts import FeatureVector, FusionError, FusionTrainingBatch, schema_for
from quantpilot.fusion.models import fit_fusion_model
from quantpilot.fusion.synthetic import synthetic_dataset
from quantpilot.research.contracts import ModelConfig, ModelKind, ResearchModelError


@pytest.fixture(scope="module")
def data():
    return synthetic_dataset("informative", observations=40, seed=47)


def batch(data, mode="price"):
    return FusionTrainingBatch(
        data.samples[:25],
        schema_for(mode),
        data.information.base.label_spec,
        data.samples[27].base.feature_date,
    )


@pytest.mark.parametrize("mode", ["price", "information", "fusion"])
def test_actual_cpu_training_and_schema_bound_prediction(data, mode):
    training = batch(data, mode)
    config = ModelConfig(ModelKind.LIGHTGBM, seed=47, rounds=6)
    fitted = fit_fusion_model(training, config)
    again = fit_fusion_model(training, config)
    vectors = tuple(sample.vector(training.schema) for sample in data.samples[28:])
    assert fitted.model_hash == again.model_hash
    assert fitted.predict(vectors) == again.predict(vectors)
    assert len(fitted.encoded_feature_names) == 2 * len(training.schema.ordered_feature_names)
    assert dict(fitted.software_versions)["lightgbm"] == "4.7.0"
    assert fitted.describe()["native_parameters"]["num_threads"] == 1
    other = schema_for("fusion" if mode != "fusion" else "price")
    with pytest.raises(FusionError, match="schema differs"):
        fitted.predict((data.samples[0].vector(other),))


def test_changed_test_information_cannot_change_fitted_training_state(data):
    from quantpilot.fusion.dataset import build_fusion_dataset
    from quantpilot.information.contracts import text_hash
    from quantpilot.information.store import InformationStore

    store = data.information.store
    cutoff = batch(data).fit_cutoff
    altered = tuple(
        replace(event, content="SYN_NEG SYN_NEG", content_hash=text_hash("SYN_NEG SYN_NEG"))
        if event.received_at.date() >= cutoff
        else event
        for event in store.events
    )
    changed = build_fusion_dataset(data.information.base, InformationStore(store.sources, altered))
    assert data.dataset_hash != changed.dataset_hash
    config = ModelConfig(ModelKind.LIGHTGBM, seed=47, rounds=3)
    original = fit_fusion_model(batch(data, "fusion"), config)
    after = fit_fusion_model(batch(changed, "fusion"), config)
    assert original.training_hash == after.training_hash
    assert original.preprocessing == after.preprocessing
    assert original.model_hash == after.model_hash


def test_independent_train_means_missing_masks_and_zero_baseline(data):
    samples = []
    for sample, value, label in zip(
        data.samples[:3],
        (Decimal(2), None, Decimal(6)),
        (Decimal(1), Decimal(3), Decimal(5)),
        strict=True,
    ):
        prices = (value,) + sample.base.feature_values[1:]
        samples.append(
            replace(
                sample,
                base=replace(sample.base, feature_values=prices, label=label),
                feature_values=prices + sample.feature_values[7:],
            )
        )
    training = replace(batch(data), samples=tuple(samples))
    with localcontext() as context:
        context.prec = 2
        context.traps[Inexact] = True
        fitted = fit_fusion_model(training, ModelConfig(ModelKind.MEAN))
    assert fitted.constant == 3  # Hand reference: (1+3+5)/3.
    assert fitted.preprocessing.means[0] == 4  # (2+6)/2; missing not an observed zero.
    assert fitted.preprocessing.observed_counts[0] == 2
    zero = fit_fusion_model(training, ModelConfig(ModelKind.ZERO))
    vectors = training.vectors
    assert zero.predict(vectors) == (0, 0, 0)
    assert fitted._encoded(vectors)[1][7] == 1.0
    assert fitted._encoded(vectors)[0][7] == 0.0


def test_all_missing_event_score_keeps_mask_and_separate_state():
    data = synthetic_dataset("withdrawal", observations=40, seed=47)
    fitted = fit_fusion_model(batch(data, "information"), ModelConfig(ModelKind.LIGHTGBM, rounds=3))
    assert fitted.preprocessing.all_missing[1]
    assert fitted.preprocessing.means[1] == 0
    assert all(vector.values[1] is None for vector in batch(data, "information").vectors)
    assert all(row[8] == 1.0 for row in fitted._encoded(batch(data, "information").vectors))


def test_preprocessing_cannot_be_swapped_between_schema_or_fold(data):
    price = fit_fusion_model(batch(data), ModelConfig(ModelKind.MEAN))
    info = fit_fusion_model(batch(data, "information"), ModelConfig(ModelKind.MEAN))
    with pytest.raises(FusionError, match="preprocessing"):
        replace(price, preprocessing=info.preprocessing).predict(batch(data).vectors)
    smaller = fit_fusion_model(
        replace(batch(data), samples=data.samples[:10]), ModelConfig(ModelKind.MEAN)
    )
    with pytest.raises(FusionError, match="preprocessing"):
        replace(price, preprocessing=smaller.preprocessing).predict(batch(data).vectors)


@pytest.mark.parametrize("value", [Decimal("1e10000"), Decimal("1e-10000")])
def test_ml_boundary_rejects_overflow_and_nonzero_underflow(data, value):
    fitted = fit_fusion_model(batch(data), ModelConfig(ModelKind.LIGHTGBM, rounds=2))
    row = data.samples[0].vector(schema_for("price"))
    changed = FeatureVector(row.schema, (value,) + row.values[1:], (True,) + row.defined_mask[1:])
    with pytest.raises(ResearchModelError, match="overflow|underflow"):
        fitted.predict((changed,))


def test_cutoff_equality_and_mask_tampering_rejected(data):
    with pytest.raises(FusionError, match="strictly before"):
        replace(batch(data), fit_cutoff=data.samples[24].base.label_available_at)
    vector = data.samples[0].vector(schema_for("price"))
    object.__setattr__(vector, "defined_mask", (True,) * 7)
    fitted = fit_fusion_model(batch(data), ModelConfig(ModelKind.ZERO))
    with pytest.raises(FusionError, match="mask"):
        fitted.predict((vector,))
    with pytest.raises(FusionError):
        replace(batch(data), fit_cutoff=data.samples[0].base.feature_date - timedelta(days=1))
