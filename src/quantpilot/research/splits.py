"""Expanding observed-date windows and auditable strict label purging."""

from datetime import date

from quantpilot.data.contracts import DateRange
from quantpilot.errors import DataValidationError
from quantpilot.research.contracts import (
    ExcludedSample,
    ResearchDataset,
    ResearchFold,
    ResearchSample,
    ResearchValidationError,
    SplitPlan,
    TrainingBatch,
    canonical_json,
    check_date,
)
from quantpilot.research.dataset import audit_dataset


def make_expanding_plan(
    dataset: ResearchDataset,
    *,
    train_dates: int = 120,
    validation_dates: int = 40,
    folds: int = 3,
    test_dates: int = 60,
) -> SplitPlan:
    """Use common union dates, reserving a fixed final test after all validation windows."""
    audit_dataset(dataset)
    for name, value, upper in (
        ("train_dates", train_dates, 20000),
        ("validation_dates", validation_dates, 20000),
        ("folds", folds, 10),
        ("test_dates", test_dates, 20000),
    ):
        if type(value) is not int or not 1 <= value <= upper:
            raise ResearchValidationError(f"{name} must be an integer in 1..{upper}")
    dates = tuple(sorted({sample.feature_date for sample in dataset.samples}))
    required = train_dates + validation_dates * folds + test_dates
    if len(dates) < required:
        raise ResearchValidationError(f"plan requires {required} observed dates; got {len(dates)}")
    validation = tuple(
        DateRange(
            dates[train_dates + index * validation_dates],
            dates[train_dates + (index + 1) * validation_dates - 1],
        )
        for index in range(folds)
    )
    test_start = train_dates + validation_dates * folds
    return SplitPlan(
        dates[0], validation, DateRange(dates[test_start], dates[test_start + test_dates - 1])
    )


def _partition(
    samples: tuple[ResearchSample, ...], boundary: date, *, training: bool
) -> tuple[tuple[ResearchSample, ...], tuple[ExcludedSample, ...]]:
    kept: list[ResearchSample] = []
    excluded: list[ExcludedSample] = []
    for sample in samples:
        reason: str | None = None
        if all(value is None for value in sample.feature_values):
            reason = "warmup"
        elif sample.label is None:
            reason = "undefined_label"
        elif sample.label_end is None or (
            sample.label_end >= boundary if training else sample.label_end > boundary
        ):
            reason = "cross_boundary"
        if reason is None:
            kept.append(sample)
        else:
            excluded.append(ExcludedSample(sample.symbol, sample.feature_date, reason))
    return tuple(kept), tuple(excluded)


def build_fold(
    dataset: ResearchDataset,
    *,
    fold_id: str,
    role: str,
    train_start: date,
    evaluation_range: DateRange,
) -> ResearchFold:
    """Audit values, then purge training equality and evaluation boundary crossings."""
    audit_dataset(dataset)
    check_date(train_start, "train_start")
    if not isinstance(evaluation_range, DateRange):
        raise ResearchValidationError("evaluation_range must be DateRange")
    try:
        window = DateRange(evaluation_range.start, evaluation_range.end)
        if train_start >= window.start:
            raise ResearchValidationError("train_start must precede evaluation")
        training, excluded_train = _partition(
            tuple(s for s in dataset.samples if train_start <= s.feature_date < window.start),
            window.start,
            training=True,
        )
        evaluation, excluded_evaluation = _partition(
            tuple(s for s in dataset.samples if window.start <= s.feature_date <= window.end),
            window.end,
            training=False,
        )
        return ResearchFold(
            fold_id,
            role,
            train_start,
            window,
            TrainingBatch(training, dataset.feature_spec, dataset.label_spec, window.start),
            evaluation,
            excluded_train,
            excluded_evaluation,
        )
    except (DataValidationError, AttributeError, TypeError, ValueError) as exc:
        raise ResearchValidationError(f"cannot build research fold: {exc}") from exc


def audit_fold(dataset: ResearchDataset, fold: ResearchFold) -> None:
    """Rebuild the complete partition, rejecting omitted rows or forged exclusion reasons."""
    if not isinstance(fold, ResearchFold):
        raise ResearchValidationError("fold must be ResearchFold")
    try:
        expected = build_fold(
            dataset,
            fold_id=fold.fold_id,
            role=fold.role,
            train_start=fold.train_start,
            evaluation_range=fold.evaluation_range,
        )
        if canonical_json(fold) != canonical_json(expected):
            raise ResearchValidationError("fold does not match the source-derived partition")
    except (DataValidationError, AttributeError, TypeError, ValueError) as exc:
        raise ResearchValidationError(f"research fold audit failed: {exc}") from exc
