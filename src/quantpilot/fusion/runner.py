"""Paired expanding-window ablations with one final-test pass and complete records."""

import json
from dataclasses import dataclass, replace
from decimal import Decimal, localcontext
from time import perf_counter
from typing import cast

from quantpilot.fusion.contracts import DISCLAIMER, MODES, FusionDataset, FusionError, FusionFold
from quantpilot.fusion.dataset import _partition, audit_fusion_dataset
from quantpilot.fusion.models import FittedFusionModel, fit_fusion_model
from quantpilot.indicators.precision import indicator_context
from quantpilot.research.contracts import (
    ModelConfig,
    ModelKind,
    SplitPlan,
    canonical_json,
    content_hash,
    json_value,
)
from quantpilot.research.models import RegressionMetrics, evaluate

DEFAULT_CONFIG = ModelConfig(ModelKind.LIGHTGBM, seed=20261114)
NamedModels = tuple[tuple[str, FittedFusionModel], ...]
FoldEvaluation = tuple[dict[str, object], tuple[Decimal, ...], dict[str, tuple[Decimal, ...]]]


@dataclass(frozen=True, slots=True)
class FusionRun:
    record_json: str
    models: tuple[NamedModels, ...]
    training_seconds: tuple[tuple[str, float], ...]

    @property
    def run_id(self) -> str:
        return content_hash(json.loads(self.record_json))

    def as_dict(self) -> dict[str, object]:
        result = cast(dict[str, object], json.loads(self.record_json))
        result["run_id"] = self.run_id
        return result


def paired_metrics(
    actual: tuple[Decimal, ...], predictions: dict[str, tuple[Decimal, ...]]
) -> dict[str, object]:
    if tuple(predictions) not in (("zero", "mean"), ("zero", "mean", *MODES)):
        raise FusionError("comparison requires complete ordered paired groups")
    metrics: dict[str, RegressionMetrics] = {
        name: evaluate(actual, values) for name, values in predictions.items()
    }
    with localcontext(indicator_context()):
        result: dict[str, object] = {
            name: {
                "metrics": json_value(value),
                "delta_vs_zero": {
                    "mae": str(value.mae - metrics["zero"].mae),
                    "rmse": str(value.rmse - metrics["zero"].rmse),
                },
                "delta_vs_mean": {
                    "mae": str(value.mae - metrics["mean"].mae),
                    "rmse": str(value.rmse - metrics["mean"].rmse),
                },
            }
            for name, value in metrics.items()
        }
        if "fusion" in metrics:
            result["fusion_minus_price"] = {
                "mae": str(metrics["fusion"].mae - metrics["price"].mae),
                "rmse": str(metrics["fusion"].rmse - metrics["price"].rmse),
            }
    return result


def _fold_record(
    fold: FusionFold, models: NamedModels
) -> tuple[dict[str, object], tuple[Decimal, ...], dict[str, tuple[Decimal, ...]]]:
    actual = tuple(sample.base.label for sample in fold.evaluation if sample.base.label is not None)
    if len(actual) != len(fold.evaluation):
        raise FusionError("evaluation contains unavailable labels")
    predictions = {
        name: model.predict(tuple(s.vector(model.schema) for s in fold.evaluation))
        for name, model in models
    }
    rows = [
        {
            "symbol": sample.base.symbol,
            "feature_date": sample.base.feature_date,
            "decision_at": sample.decision_at,
            "label_end": sample.base.label_end,
            "label_available_at": sample.base.label_available_at,
            "actual": label,
            "predictions": {name: values[i] for name, values in predictions.items()},
        }
        for i, (sample, label) in enumerate(zip(fold.evaluation, actual, strict=True))
    ]
    coverage = {
        "no_event_rows": sum(not s.information.used_event_ids for s in fold.evaluation),
        **{
            name: sum(getattr(s.information, name) > 0 for s in fold.evaluation)
            for name in (
                "active_count",
                "unknown_count",
                "pending_count",
                "withdrawn_count",
                "ambiguous_count",
                "conflict_count",
            )
        },
        "missing_by_column": tuple(
            sum(s.feature_values[i] is None for s in fold.evaluation) for i in range(14)
        ),
    }
    record = {
        "fold_id": fold.base.fold_id,
        "role": fold.base.role,
        "fit_cutoff": fold.base.training.fit_cutoff,
        "train_start": fold.training[0].base.feature_date,
        "train_end": fold.training[-1].base.feature_date,
        "max_training_label_available_at": max(
            s.base.label_available_at
            for s in fold.training
            if s.base.label_available_at is not None
        ),
        "evaluation_range": fold.base.evaluation_range,
        "train_count": len(fold.training),
        "evaluation_count": len(fold.evaluation),
        "common_sample_hash": fold.common_sample_hash,
        "excluded_train": fold.base.excluded_train,
        "excluded_evaluation": fold.base.excluded_evaluation,
        "models": {name: model.describe() for name, model in models},
        "predictions": rows,
        "comparison": paired_metrics(actual, predictions),
        "coverage": coverage,
    }
    return record, actual, predictions


def _record(
    dataset: FusionDataset,
    plan: SplitPlan,
    config: ModelConfig,
    folds: tuple[FusionFold, ...],
    models: tuple[NamedModels, ...],
    *,
    validate_models: bool,
    evaluated: tuple[FoldEvaluation, ...] | None = None,
) -> dict[str, object]:
    records = []
    all_actual: list[Decimal] = []
    all_predictions: dict[str, list[Decimal]] = {}
    test_summary: dict[str, object] = {}
    groups = tuple(name for name, _ in models[0])
    for index, (fold, fitted) in enumerate(zip(folds, models, strict=True)):
        if tuple(name for name, _ in fitted) != groups:
            raise FusionError("all folds require the same paired groups")
        if validate_models:
            names = tuple(name for name, _ in fitted)
            if names not in (("zero", "mean"), ("zero", "mean", *MODES)):
                raise FusionError("missing or reordered experiment groups")
            for name, model in fitted:
                kind = (
                    ModelKind.ZERO
                    if name == "zero"
                    else ModelKind.MEAN
                    if name == "mean"
                    else ModelKind.LIGHTGBM
                )
                mode = "price" if name in ("zero", "mean") else name
                batch = fold.batch(mode)
                expected_config = replace(config, kind=kind)
                if (
                    model.config != expected_config
                    or model.schema != batch.schema
                    or model.training_hash != batch.training_hash
                ):
                    raise FusionError("model training/schema/parameters not bound to common fold")
                reference = fit_fusion_model(
                    batch,
                    replace(
                        expected_config, kind=ModelKind.MEAN if name == "mean" else ModelKind.ZERO
                    ),
                )
                if (
                    model.preprocessing != reference.preprocessing
                    or model.constant != reference.constant
                ):
                    raise FusionError("preprocessing or baseline not fitted only on training rows")
        record, actual, predicted = (
            _fold_record(fold, fitted) if evaluated is None else evaluated[index]
        )
        records.append(record)
        if fold.base.role == "validation":
            all_actual.extend(actual)
            for name, values in predicted.items():
                all_predictions.setdefault(name, []).extend(values)
        else:
            test_summary = paired_metrics(actual, predicted)
    return {
        "schema": "quantpilot.fusion-run.v1",
        "disclaimer": DISCLAIMER,
        "is_synthetic": True,
        "dataset_hash": dataset.dataset_hash,
        "plan": plan,
        "config": config,
        "folds": records,
        "validation_summary": paired_metrics(
            tuple(all_actual), {name: tuple(values) for name, values in all_predictions.items()}
        ),
        "test_summary": test_summary,
        "test_evaluations_in_protocol": 1,
        "limitations": [
            "synthetic causal process only; no real-market predictive evidence",
            "no statistical significance or independent-label assumption",
            "fixed configuration; no selection or early stopping",
            "manual repeated test access cannot be prevented by an in-memory API",
            "audit checks source/transform/prediction consistency, not native training provenance",
        ],
    }


def _folds(dataset: FusionDataset, plan: SplitPlan) -> tuple[FusionFold, ...]:
    if type(plan) is not SplitPlan:
        raise FusionError("ablation requires SplitPlan")
    plan.__post_init__()
    return tuple(
        _partition(
            dataset,
            fold_id=f"validation-{i + 1}",
            role="validation",
            train_start=plan.train_start,
            evaluation_range=window,
        )
        for i, window in enumerate(plan.validation_ranges)
    ) + (
        _partition(
            dataset,
            fold_id="final-test",
            role="test",
            train_start=plan.train_start,
            evaluation_range=plan.test_range,
        ),
    )


def run_ablation(
    dataset: FusionDataset,
    plan: SplitPlan,
    *,
    lightgbm: bool = True,
    config: ModelConfig = DEFAULT_CONFIG,
) -> FusionRun:
    audit_fusion_dataset(dataset)
    if type(lightgbm) is not bool or type(config) is not ModelConfig:
        raise FusionError("explicit bounded model configuration required")
    config.__post_init__()
    if config.kind is not ModelKind.LIGHTGBM:
        raise FusionError("shared config must describe the LightGBM group")
    folds = _folds(dataset, plan)
    groups = ("zero", "mean", *MODES) if lightgbm else ("zero", "mean")
    fitted_folds: list[NamedModels] = []
    evaluated = []
    durations = []
    for fold in folds:  # All validation fits precede the one final-test fit/evaluation.
        fitted = []
        for name in groups:
            kind = (
                ModelKind.ZERO
                if name == "zero"
                else ModelKind.MEAN
                if name == "mean"
                else ModelKind.LIGHTGBM
            )
            training = fold.batch("price" if name in ("zero", "mean") else name)
            start = perf_counter()
            model = fit_fusion_model(training, replace(config, kind=kind))
            durations.append((fold.base.fold_id + ":" + name, perf_counter() - start))
            fitted.append((name, model))
        fitted_folds.append(tuple(fitted))
        evaluated.append(_fold_record(fold, tuple(fitted)))
    models = tuple(fitted_folds)
    record = _record(
        dataset, plan, config, folds, models, validate_models=False, evaluated=tuple(evaluated)
    )
    return FusionRun(canonical_json(record), models, tuple(durations))


def audit_ablation(dataset: FusionDataset, plan: SplitPlan, run: FusionRun) -> None:
    """Reconstruct partitions, training transforms, predictions and all paired statistics.

    Re-predicts frozen in-memory models; never retrains LightGBM or selects a parameter.
    This is verification of an already exposed test record, not a new untouched test.
    It does not certify native training provenance against coordinated replacement of
    Python objects, model text and metadata. No external native-model import is supported.
    """
    audit_fusion_dataset(dataset)
    if type(run) is not FusionRun:
        raise FusionError("expected in-memory fusion run with fitted models")
    folds = _folds(dataset, plan)
    if len(run.models) != len(folds) or not run.models or not run.models[0]:
        raise FusionError("run model folds do not match fixed plan")
    config = replace(run.models[0][0][1].config, kind=ModelKind.LIGHTGBM)
    expected = _record(dataset, plan, config, folds, run.models, validate_models=True)
    if canonical_json(expected) != run.record_json:
        raise FusionError("run differs from source-bound paired predictions and metrics")
