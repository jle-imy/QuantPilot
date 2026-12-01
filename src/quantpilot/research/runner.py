"""Fixed-configuration expanding validation followed by one untouched final test."""

import json
import platform
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal, localcontext
from typing import cast

from quantpilot import __version__
from quantpilot.indicators.precision import indicator_context
from quantpilot.research.contracts import (
    DISCLAIMER,
    ModelConfig,
    ModelKind,
    ResearchDataset,
    ResearchFold,
    ResearchValidationError,
    SplitPlan,
    canonical_json,
    content_hash,
    json_value,
)
from quantpilot.research.dataset import audit_dataset
from quantpilot.research.models import RegressionMetrics, evaluate, fit_model
from quantpilot.research.splits import build_fold

_DEFAULT_MODELS = (ModelConfig(ModelKind.ZERO), ModelConfig(ModelKind.MEAN))


@dataclass(frozen=True, slots=True)
class ResearchRunSummary:
    """A canonical immutable record; accessors return new mutable copies, never internal state."""

    record_json: str

    def __post_init__(self) -> None:
        if not isinstance(self.record_json, str):
            raise ResearchValidationError("run record must be canonical JSON text")
        try:
            record = json.loads(self.record_json)
        except (ValueError, TypeError) as exc:
            raise ResearchValidationError("invalid run JSON") from exc
        if (
            not isinstance(record, dict)
            or canonical_json(record) != self.record_json
            or record.get("schema") != "quantpilot.research-run.v1"
            or record.get("disclaimer") != DISCLAIMER
            or record.get("is_synthetic") is not True
        ):
            raise ResearchValidationError("unsupported or noncanonical synthetic run record")

    @property
    def run_id(self) -> str:
        """Identity of all recorded results and environment, with no fabricated wall time."""
        return content_hash(json.loads(self.record_json))

    def as_dict(self) -> dict[str, object]:
        """A detached display/export copy carrying its verifiable content identity."""
        result = cast(dict[str, object], json.loads(self.record_json))
        result["run_id"] = self.run_id
        return result


def _metric_comparison(metrics: dict[str, RegressionMetrics]) -> dict[str, object]:
    result: dict[str, object] = {}
    with localcontext(indicator_context()):
        for kind, metric in metrics.items():
            result[kind] = {
                "metrics": json_value(metric),
                "delta_vs_zero": {
                    "mae": str(metric.mae - metrics["zero"].mae),
                    "rmse": str(metric.rmse - metrics["zero"].rmse),
                },
                "delta_vs_mean": {
                    "mae": str(metric.mae - metrics["mean"].mae),
                    "rmse": str(metric.rmse - metrics["mean"].rmse),
                },
            }
    return result


def _run_fold(
    fold: ResearchFold,
    configs: tuple[ModelConfig, ...],
) -> tuple[dict[str, object], dict[str, tuple[Decimal, ...]], tuple[Decimal, ...]]:
    actual = tuple(sample.label for sample in fold.evaluation if sample.label is not None)
    features = tuple(sample.feature_values for sample in fold.evaluation)
    models: list[dict[str, object]] = []
    metrics: dict[str, RegressionMetrics] = {}
    predictions: dict[str, tuple[Decimal, ...]] = {}
    for config in configs:
        # Training has no evaluation features, labels, model selector, or external preprocessor.
        fitted = fit_model(fold.training, config)
        predicted = fitted.predict(features)
        metrics[config.kind.value] = evaluate(actual, predicted)
        predictions[config.kind.value] = predicted
        models.append(
            {
                "fit": fitted.describe(),
                "predictions": [
                    {
                        "symbol": sample.symbol,
                        "feature_date": sample.feature_date.isoformat(),
                        "decision_rule": sample.decision_rule,
                        "label_start": sample.label_start.isoformat(),
                        "label_end": sample.label_end.isoformat() if sample.label_end else None,
                        "actual": str(label),
                        "predicted": str(prediction),
                    }
                    for sample, label, prediction in zip(
                        fold.evaluation, actual, predicted, strict=True
                    )
                ],
            }
        )
    training = fold.training.samples
    result: dict[str, object] = {
        "fold_id": fold.fold_id,
        "role": fold.role,
        "train_start": fold.train_start.isoformat(),
        "actual_train_start": training[0].feature_date.isoformat(),
        "actual_train_end": training[-1].feature_date.isoformat(),
        "fit_cutoff": fold.training.fit_cutoff.isoformat(),
        "max_training_label_available_at": max(
            s.label_available_at for s in training if s.label_available_at is not None
        ).isoformat(),
        "evaluation_range": json_value(fold.evaluation_range),
        "train_count": len(training),
        "evaluation_count": len(actual),
        "training_hash": fold.training.training_hash,
        "excluded_train": json_value(fold.excluded_train),
        "excluded_evaluation": json_value(fold.excluded_evaluation),
        "exclusion_counts": {
            "train": {
                reason: Counter(s.reason for s in fold.excluded_train)[reason]
                for reason in ("warmup", "undefined_label", "cross_boundary")
            },
            "evaluation": {
                reason: Counter(s.reason for s in fold.excluded_evaluation)[reason]
                for reason in ("warmup", "undefined_label", "cross_boundary")
            },
        },
        "models": models,
        "comparison": _metric_comparison(metrics),
    }
    return result, predictions, actual


def run_research(
    dataset: ResearchDataset,
    plan: SplitPlan,
    configs: tuple[ModelConfig, ...] = _DEFAULT_MODELS,
) -> ResearchRunSummary:
    """No parameter search or early stopping; the test fold is built only after validation."""
    audit_dataset(dataset)
    if not isinstance(plan, SplitPlan):
        raise ResearchValidationError("run requires SplitPlan")
    plan = SplitPlan(plan.train_start, plan.validation_ranges, plan.test_range)
    if (
        not isinstance(configs, tuple)
        or any(not isinstance(c, ModelConfig) for c in configs)
        or tuple(c.kind for c in configs)
        not in (
            (ModelKind.ZERO, ModelKind.MEAN),
            (ModelKind.ZERO, ModelKind.MEAN, ModelKind.LIGHTGBM),
        )
    ):
        raise ResearchValidationError("run requires zero/mean and optionally one fixed LightGBM")
    # Deep reconstruction catches mutated configuration before any fitting begins.
    configs = tuple(
        ModelConfig(
            c.kind,
            c.seed,
            c.rounds,
            c.learning_rate,
            c.num_leaves,
            c.max_depth,
            c.min_data_in_leaf,
            c.threads,
        )
        for c in configs
    )
    folds: list[dict[str, object]] = []
    all_actual: list[Decimal] = []
    all_predictions: dict[str, list[Decimal]] = {c.kind.value: [] for c in configs}
    for index, window in enumerate(plan.validation_ranges):
        fold = build_fold(
            dataset,
            fold_id=f"validation-{index + 1}",
            role="validation",
            train_start=plan.train_start,
            evaluation_range=window,
        )
        result, predicted, actual = _run_fold(fold, configs)
        folds.append(result)
        all_actual.extend(actual)
        for kind in all_predictions:
            all_predictions[kind].extend(predicted[kind])
    validation_metrics = {
        kind: evaluate(tuple(all_actual), tuple(values)) for kind, values in all_predictions.items()
    }
    final_fold = build_fold(
        dataset,
        fold_id="final-test",
        role="test",
        train_start=plan.train_start,
        evaluation_range=plan.test_range,
    )
    final, _, _ = _run_fold(final_fold, configs)
    folds.append(final)
    record = {
        "schema": "quantpilot.research-run.v1",
        "disclaimer": DISCLAIMER,
        "is_synthetic": True,
        "dataset_hash": dataset.dataset_hash,
        "dataset_manifest": dataset.manifest,
        "sample_count": len(dataset.samples),
        "rows_after_final_test": sum(s.feature_date > plan.test_range.end for s in dataset.samples),
        "split_policy": "expanding-strict-label-cutoff-v1",
        "plan": json_value(plan),
        "model_configs": json_value(configs),
        "model_selection": "none; fixed configs; no early stopping; final test evaluated once",
        "folds": folds,
        "validation_aggregate": _metric_comparison(validation_metrics),
        "final_test": final["comparison"],
        "environment": {
            "quantpilot": __version__,
            "python": platform.python_version(),
            "platform": platform.platform(),
            "machine": platform.machine(),
        },
        "known_limitations": [
            DISCLAIMER,
            "historical availability unknown",
            "no trading calendar, corporate action or execution model",
            "price change is not attainable trading return",
            "same-environment reproducibility only; no statistical significance claim",
            "manual repeated holdout inspection cannot be prevented by this API",
        ],
    }
    return ResearchRunSummary(canonical_json(record))
