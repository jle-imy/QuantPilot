"""Independent date-based purging and deliberate invalid partitions."""

from dataclasses import replace
from datetime import date

import pytest

from quantpilot.data.contracts import DateRange
from quantpilot.research.contracts import (
    FeatureSpec,
    LabelSpec,
    ResearchValidationError,
    TrainingBatch,
)
from quantpilot.research.dataset import build_dataset
from quantpilot.research.splits import audit_fold, build_fold, make_expanding_plan
from quantpilot.research.synthetic import synthetic_sources


def data(horizon=5, columns=None):
    spec = FeatureSpec() if columns is None else FeatureSpec(columns)
    return build_dataset(synthetic_sources(observations=100, symbols=2), spec, LabelSpec(horizon))


def test_irregular_multisymbol_purge_uses_dates_not_pooled_row_offset():
    dataset = data(10)
    plan = make_expanding_plan(dataset, train_dates=60, validation_dates=30, folds=2, test_dates=30)
    for index, window in enumerate((*plan.validation_ranges, plan.test_range)):
        fold = build_fold(
            dataset,
            fold_id=str(index),
            role="test" if index == 2 else "validation",
            train_start=plan.train_start,
            evaluation_range=window,
        )
        audit_fold(dataset, fold)
        expected_train = tuple(
            s
            for s in dataset.samples
            if s.feature_date < window.start
            and s.label_end is not None
            and s.label_end < window.start
        )
        assert fold.training.samples == expected_train
        assert not (
            {s.feature_date for s in fold.training.samples}
            & {s.feature_date for s in fold.evaluation}
        )
        assert all(s.label_available_at < window.start for s in fold.training.samples)
        assert all(s.label_end <= window.end for s in fold.evaluation)
        assert {s.symbol for s in fold.training.samples} == {"000000.SH", "000000.SZ"}
        assert any(s.reason == "cross_boundary" for s in fold.excluded_train)


def test_training_equality_boundary_rejected_again_at_model_contract():
    dataset = data(1)
    sample = next(s for s in dataset.samples if s.label is not None)
    with pytest.raises(ResearchValidationError, match="unavailable"):
        TrainingBatch((sample,), dataset.feature_spec, dataset.label_spec, sample.label_end)


def test_warmup_tail_and_crossing_have_explicit_mutually_exclusive_reasons():
    dataset = build_dataset(
        synthetic_sources(observations=100), FeatureSpec(("rsi14",)), LabelSpec(5)
    )
    dates = [s.feature_date for s in dataset.samples]
    fold = build_fold(
        dataset,
        fold_id="test",
        role="test",
        train_start=dates[0],
        evaluation_range=DateRange(dates[50], dates[-1]),
    )
    assert sum(s.reason == "warmup" for s in fold.excluded_train) == 14
    assert sum(s.reason == "cross_boundary" for s in fold.excluded_train) == 5
    assert sum(s.reason == "undefined_label" for s in fold.excluded_evaluation) == 5
    assert len(fold.training.samples) + len(fold.excluded_train) == 50
    assert len(fold.evaluation) + len(fold.excluded_evaluation) == 50


def test_forged_omitted_row_exclusion_and_shuffled_training_are_detected():
    dataset = data()
    plan = make_expanding_plan(dataset, train_dates=60, validation_dates=30, folds=1, test_dates=30)
    fold = build_fold(
        dataset,
        fold_id="one",
        role="validation",
        train_start=plan.train_start,
        evaluation_range=plan.validation_ranges[0],
    )
    forged = replace(fold, evaluation=fold.evaluation[1:])
    with pytest.raises(ResearchValidationError):
        audit_fold(dataset, forged)
    with pytest.raises(ResearchValidationError):
        audit_fold(dataset, replace(fold, excluded_train=()))
    for samples in (fold.training.samples[::-1], fold.training.samples + fold.training.samples):
        with pytest.raises(ResearchValidationError):
            replace(fold.training, samples=samples)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"folds": 0},
        {"folds": 11},
        {"train_dates": True},
        {"test_dates": -1},
        {"validation_dates": 0},
        {"train_dates": 10000},
    ],
)
def test_invalid_or_insufficient_plan(kwargs):
    with pytest.raises(ResearchValidationError):
        make_expanding_plan(data(), **kwargs)


def test_empty_training_or_evaluation_fails():
    dataset = data(100)
    with pytest.raises(ResearchValidationError):
        build_fold(
            dataset,
            fold_id="empty",
            role="test",
            train_start=date(2020, 1, 1),
            evaluation_range=DateRange(date(2020, 2, 1), date(2020, 3, 1)),
        )


def test_preprocessing_cannot_accept_full_dataset_as_training():
    dataset = data(1)
    plan = make_expanding_plan(dataset, train_dates=60, validation_dates=30, folds=1, test_dates=30)
    full_defined = tuple(s for s in dataset.samples if s.label is not None)
    with pytest.raises(ResearchValidationError, match="unavailable"):
        TrainingBatch(
            full_defined, dataset.feature_spec, dataset.label_spec, plan.validation_ranges[0].start
        )
