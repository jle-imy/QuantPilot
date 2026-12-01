"""Fold-local immutable predictors and independent Decimal research metrics."""

import importlib
import platform
from dataclasses import dataclass
from decimal import Decimal, DecimalException, localcontext
from importlib.metadata import PackageNotFoundError, version
from math import isfinite

from quantpilot.indicators.precision import indicator_context
from quantpilot.research.contracts import (
    FeatureRow,
    FeatureSpec,
    ModelConfig,
    ModelKind,
    ResearchModelError,
    ResearchValidationError,
    TrainingBatch,
    content_hash,
    json_value,
)


def _rows(rows: tuple[FeatureRow, ...], spec: FeatureSpec) -> None:
    if not isinstance(rows, tuple) or len(rows) > 20000:
        raise ResearchValidationError("prediction rows must be a tuple of at most 20000 rows")
    for row in rows:
        if not isinstance(row, tuple) or len(row) != len(spec.columns):
            raise ResearchValidationError("feature dimension does not match model schema")
        if any(v is not None and (not isinstance(v, Decimal) or not v.is_finite()) for v in row):
            raise ResearchValidationError("model features require finite Decimal or None")


def _float(value: Decimal) -> float:
    """The explicit approximate ML boundary; original Decimal inputs are retained."""
    try:
        result = float(value)
    except (ValueError, OverflowError) as exc:
        raise ResearchModelError("value exceeds finite ML float range") from exc
    if not isfinite(result) or (value != 0 and result == 0):
        raise ResearchModelError("value overflows or nonzero value underflows at ML boundary")
    return result


@dataclass(frozen=True, slots=True)
class PreprocessingState:
    """Column means fitted exclusively on the current training batch."""

    means: tuple[Decimal, ...]
    observed_counts: tuple[int, ...]
    all_missing: tuple[bool, ...]

    def transform(self, rows: tuple[FeatureRow, ...]) -> tuple[tuple[Decimal, ...], ...]:
        """Apply frozen fill values; validation and test never update this state."""
        if not isinstance(rows, tuple) or any(
            not isinstance(row, tuple)
            or len(row) != len(self.means)
            or any(v is not None and (not isinstance(v, Decimal) or not v.is_finite()) for v in row)
            for row in rows
        ):
            raise ResearchValidationError("transform requires finite schema-aligned feature rows")
        return tuple(
            tuple(
                mean if value is None else value
                for value, mean in zip(row, self.means, strict=True)
            )
            for row in rows
        )


@dataclass(frozen=True, slots=True)
class FittedModel:
    """Frozen fit result: no mutable learner or evaluation labels are retained."""

    config: ModelConfig
    training_hash: str
    feature_spec: FeatureSpec
    preprocessing: PreprocessingState
    constant: Decimal
    software_versions: tuple[tuple[str, str], ...]
    model_text: str | None = None

    @property
    def model_hash(self) -> str:
        """Identity covers training, ordered schema, transform, parameters and software."""
        return content_hash(self)

    def describe(self) -> dict[str, object]:
        """Return serializable provenance and learned statistics, never the mutable learner."""
        return {
            "config": json_value(self.config),
            "feature_spec": json_value(self.feature_spec),
            "training_hash": self.training_hash,
            "model_hash": self.model_hash,
            "preprocessing": json_value(self.preprocessing),
            "software_versions": dict(self.software_versions),
            "model_version": dict(self.software_versions)["model"],
            "native_parameters": lightgbm_parameters(self.config)
            if self.config.kind is ModelKind.LIGHTGBM
            else None,
        }

    def predict(self, rows: tuple[FeatureRow, ...]) -> tuple[Decimal, ...]:
        """Predict features only, retaining their supplied order and legitimate zeroes."""
        _rows(rows, self.feature_spec)
        if self.config.kind is ModelKind.LIGHTGBM:
            if not rows:
                return ()
            if self.model_text is None:
                raise ResearchModelError("LightGBM state is missing model text")
            transformed = self.preprocessing.transform(rows)
            matrix = tuple(tuple(_float(v) for v in row) for row in transformed)
            try:
                lgb = importlib.import_module("lightgbm")
                np = importlib.import_module("numpy")
                booster = lgb.Booster(model_str=self.model_text)
                raw = booster.predict(
                    np.asarray(matrix, dtype=np.float64), num_threads=self.config.threads
                )
                predicted = tuple(Decimal(str(float(value))) for value in raw)
            except Exception as exc:
                raise ResearchModelError("LightGBM prediction failed") from exc
            if len(predicted) != len(rows) or any(not v.is_finite() for v in predicted):
                raise ResearchModelError("LightGBM returned invalid predictions")
            return predicted
        return tuple(self.constant for _ in rows)


def fit_model(training: TrainingBatch, config: ModelConfig) -> FittedModel:
    """Fit one new fold with no dataset, validation, test or external transform argument."""
    if not isinstance(training, TrainingBatch) or not isinstance(config, ModelConfig):
        raise ResearchValidationError("fit requires TrainingBatch and ModelConfig")
    checked = TrainingBatch(
        training.samples, training.feature_spec, training.label_spec, training.fit_cutoff
    )
    config = ModelConfig(
        config.kind,
        config.seed,
        config.rounds,
        config.learning_rate,
        config.num_leaves,
        config.max_depth,
        config.min_data_in_leaf,
        config.threads,
    )
    try:
        with localcontext(indicator_context()):
            means: list[Decimal] = []
            counts: list[int] = []
            for index in range(len(checked.feature_spec.columns)):
                values = tuple(
                    row.feature_values[index]
                    for row in checked.samples
                    if row.feature_values[index] is not None
                )
                defined = tuple(value for value in values if value is not None)
                counts.append(len(defined))
                means.append(sum(defined, Decimal(0)) / len(defined) if defined else Decimal(0))
            labels = tuple(row.label for row in checked.samples if row.label is not None)
            constant = (
                sum(labels, Decimal(0)) / len(labels)
                if config.kind is ModelKind.MEAN
                else Decimal(0)
            )
    except DecimalException as exc:
        raise ResearchModelError("training statistics exceed Decimal research range") from exc
    preprocessing = PreprocessingState(tuple(means), tuple(counts), tuple(n == 0 for n in counts))
    if config.kind is ModelKind.LIGHTGBM:
        return _fit_lightgbm(checked, config, preprocessing)
    return FittedModel(
        config,
        checked.training_hash,
        checked.feature_spec,
        preprocessing,
        constant,
        (("python", platform.python_version()), ("model", "stdlib-baseline-v1")),
    )


def _fit_lightgbm(
    training: TrainingBatch,
    config: ModelConfig,
    preprocessing: PreprocessingState,
) -> FittedModel:
    """Native CPU adapter; deliberately no evaluation set, callbacks or early stopping API."""
    try:
        lgb = importlib.import_module("lightgbm")
        np = importlib.import_module("numpy")
    except (ImportError, OSError) as exc:
        raise ResearchModelError(
            "LightGBM unavailable; install the optional requirements-ml.lock in project .venv"
        ) from exc
    matrix = tuple(
        tuple(_float(value) for value in row)
        for row in preprocessing.transform(
            tuple(sample.feature_values for sample in training.samples)
        )
    )
    labels = tuple(_float(s.label) for s in training.samples if s.label is not None)
    params = lightgbm_parameters(config)
    try:
        train_set = lgb.Dataset(
            np.asarray(matrix, dtype=np.float64),
            label=np.asarray(labels, dtype=np.float64),
            feature_name=list(training.feature_spec.columns),
            free_raw_data=True,
        )
        booster = lgb.train(params, train_set, num_boost_round=config.rounds)
        model_text = str(booster.model_to_string())
    except Exception as exc:
        raise ResearchModelError("bounded CPU LightGBM training failed") from exc
    software: list[tuple[str, str]] = [
        ("python", platform.python_version()),
        ("model", "native-lightgbm-v1"),
    ]
    for name in ("lightgbm", "numpy", "scipy", "narwhals", "scikit-learn"):
        try:
            installed = version(name)
        except PackageNotFoundError:
            installed = "not installed (not required)"
        software.append((name, installed))
    return FittedModel(
        config,
        training.training_hash,
        training.feature_spec,
        preprocessing,
        Decimal(0),
        tuple(software),
        model_text,
    )


def lightgbm_parameters(config: ModelConfig) -> dict[str, object]:
    """The entire supported native parameter map, with deterministic bounded CPU resources."""
    return {
        "objective": "regression",
        "metric": "l2",
        "device_type": "cpu",
        "num_threads": config.threads,
        "deterministic": True,
        "force_col_wise": True,
        "seed": config.seed,
        "data_random_seed": config.seed,
        "bagging_seed": config.seed,
        "feature_fraction_seed": config.seed,
        "extra_seed": config.seed,
        "drop_seed": config.seed,
        "learning_rate": config.learning_rate,
        "num_leaves": config.num_leaves,
        "max_depth": config.max_depth,
        "min_data_in_leaf": config.min_data_in_leaf,
        "max_bin": 63,
        "feature_pre_filter": False,
        "verbosity": -1,
    }


@dataclass(frozen=True, slots=True)
class RegressionMetrics:
    """All supplied evaluation rows count equally; errors are price-change proportions."""

    count: int
    mae: Decimal
    rmse: Decimal


def evaluate(actual: tuple[Decimal, ...], predicted: tuple[Decimal, ...]) -> RegressionMetrics:
    """Compute MAE and RMSE without float conversion or ambient Decimal context."""
    if (
        not isinstance(actual, tuple)
        or not isinstance(predicted, tuple)
        or not actual
        or len(actual) != len(predicted)
        or any(not isinstance(v, Decimal) or not v.is_finite() for v in (*actual, *predicted))
    ):
        raise ResearchValidationError("metrics require equal nonempty tuples of finite Decimals")
    try:
        with localcontext(indicator_context()):
            errors = tuple(a - p for a, p in zip(actual, predicted, strict=True))
            mae = sum((abs(error) for error in errors), Decimal(0)) / len(errors)
            mse = sum((error * error for error in errors), Decimal(0)) / len(errors)
            return RegressionMetrics(len(errors), mae, mse.sqrt())
    except DecimalException as exc:
        raise ResearchModelError("evaluation exceeds Decimal research range") from exc
