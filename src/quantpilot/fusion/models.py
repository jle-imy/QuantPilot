"""Schema-bound native CPU models with independently fitted per-fold preprocessing."""

import importlib
import platform
from dataclasses import dataclass
from decimal import Decimal, DecimalException, localcontext
from importlib.metadata import version
from math import isfinite

from quantpilot.fusion.contracts import (
    FeatureVector,
    FusionError,
    FusionTrainingBatch,
    ModelFeatureSchema,
)
from quantpilot.indicators.precision import indicator_context
from quantpilot.research.contracts import (
    ModelConfig,
    ModelKind,
    ResearchModelError,
    content_hash,
    json_value,
)
from quantpilot.research.models import PreprocessingState, lightgbm_parameters


def _float(value: Decimal) -> float:
    result = float(value)
    if not isfinite(result) or (value != 0 and result == 0):
        raise ResearchModelError("fusion ML float overflow or nonzero underflow")
    return result


@dataclass(frozen=True, slots=True)
class FusionPreprocessingState:
    schema_hash: str
    training_hash: str
    means: tuple[Decimal, ...]
    observed_counts: tuple[int, ...]
    all_missing: tuple[bool, ...]

    def transform(
        self, rows: tuple[tuple[Decimal | None, ...], ...]
    ) -> tuple[tuple[Decimal, ...], ...]:
        return PreprocessingState(self.means, self.observed_counts, self.all_missing).transform(
            rows
        )


@dataclass(frozen=True, slots=True)
class FittedFusionModel:
    config: ModelConfig
    training_hash: str
    schema: ModelFeatureSchema
    preprocessing: FusionPreprocessingState
    constant: Decimal
    software_versions: tuple[tuple[str, str], ...]
    model_text: str | None = None

    def _validate(self) -> None:
        if type(self.schema) is not ModelFeatureSchema or type(self.config) is not ModelConfig:
            raise FusionError("model schema/config mismatch")
        self.schema.__post_init__()
        self.config.__post_init__()
        state = self.preprocessing
        size = len(self.schema.ordered_feature_names)
        if (
            type(state) is not FusionPreprocessingState
            or state.schema_hash != self.schema.schema_hash
            or state.training_hash != self.training_hash
            or len(state.means) != size
            or len(state.observed_counts) != size
            or len(state.all_missing) != size
            or any(type(v) is not bool for v in state.all_missing)
            or any(type(v) is not Decimal or not v.is_finite() for v in state.means)
            or any(type(n) is not int or n < 0 for n in state.observed_counts)
            or state.all_missing != tuple(n == 0 for n in state.observed_counts)
            or type(self.constant) is not Decimal
            or not self.constant.is_finite()
        ):
            raise FusionError("invalid model preprocessing state")
        if (self.config.kind is ModelKind.LIGHTGBM) != (self.model_text is not None):
            raise FusionError("model state kind mismatch")

    @property
    def model_hash(self) -> str:
        self._validate()
        return content_hash(self)

    def describe(self) -> dict[str, object]:
        return {
            "schema": json_value(self.schema),
            "schema_hash": self.schema.schema_hash,
            "config": json_value(self.config),
            "training_hash": self.training_hash,
            "model_hash": self.model_hash,
            "preprocessing": json_value(self.preprocessing),
            "software_versions": dict(self.software_versions),
            "encoded_feature_names": self.encoded_feature_names,
            "native_parameters": lightgbm_parameters(self.config)
            if self.config.kind is ModelKind.LIGHTGBM
            else None,
        }

    @property
    def encoded_feature_names(self) -> tuple[str, ...]:
        names = self.schema.ordered_feature_names
        return names + tuple(name + "__missing" for name in names)

    def _encoded(self, rows: tuple[FeatureVector, ...]) -> tuple[tuple[float, ...], ...]:
        filled = self.preprocessing.transform(tuple(row.values for row in rows))
        return tuple(
            tuple(_float(v) for v in values) + tuple(0.0 if v else 1.0 for v in row.defined_mask)
            for values, row in zip(filled, rows, strict=True)
        )

    def predict(self, rows: tuple[FeatureVector, ...]) -> tuple[Decimal, ...]:
        self._validate()
        if type(rows) is not tuple or len(rows) > 2000:
            raise FusionError("prediction requires bounded immutable vectors")
        for row in rows:
            if type(row) is not FeatureVector:
                raise FusionError("prediction requires schema-bound vectors")
            row.__post_init__()
            if row.schema != self.schema:
                raise FusionError("prediction schema differs from trained schema")
        if self.config.kind is not ModelKind.LIGHTGBM:
            return tuple(self.constant for _ in rows)
        if not rows:
            return ()
        matrix = self._encoded(rows)
        try:
            lgb = importlib.import_module("lightgbm")
            np = importlib.import_module("numpy")
            booster = lgb.Booster(model_str=self.model_text)
            if tuple(booster.feature_name()) != self.encoded_feature_names:
                raise FusionError("native model feature schema mismatch")
            raw = booster.predict(np.asarray(matrix, dtype=np.float64), num_threads=1)
            predicted = tuple(Decimal(str(float(value))) for value in raw)
        except Exception as exc:
            raise ResearchModelError("fusion LightGBM prediction failed") from exc
        if len(predicted) != len(rows) or any(not value.is_finite() for value in predicted):
            raise ResearchModelError("invalid fusion predictions")
        return predicted


def fit_fusion_model(training: FusionTrainingBatch, config: ModelConfig) -> FittedFusionModel:
    if type(training) is not FusionTrainingBatch or type(config) is not ModelConfig:
        raise FusionError("fit requires fusion training batch and ModelConfig")
    training.__post_init__()
    config.__post_init__()
    rows = training.vectors
    labels = tuple(
        sample.base.label for sample in training.samples if sample.base.label is not None
    )
    try:
        with localcontext(indicator_context()):
            columns = tuple(
                tuple(row.values[i] for row in rows if row.values[i] is not None)
                for i in range(len(training.schema.ordered_feature_names))
            )
            defined = tuple(tuple(v for v in column if v is not None) for column in columns)
            means = tuple(
                sum(column, Decimal(0)) / len(column) if column else Decimal(0)
                for column in defined
            )
            constant = (
                sum(labels, Decimal(0)) / len(labels)
                if config.kind is ModelKind.MEAN
                else Decimal(0)
            )
    except DecimalException as exc:
        raise ResearchModelError("fusion statistics exceed Decimal range") from exc
    training_hash = training.training_hash
    state = FusionPreprocessingState(
        training.schema.schema_hash,
        training_hash,
        means,
        tuple(map(len, defined)),
        tuple(not c for c in defined),
    )
    software: tuple[tuple[str, str], ...] = (
        ("python", platform.python_version()),
        ("model", "fusion-stdlib-v1"),
    )
    initial = FittedFusionModel(
        config, training.training_hash, training.schema, state, constant, software
    )
    if config.kind is not ModelKind.LIGHTGBM:
        initial._validate()
        return initial
    try:
        lgb = importlib.import_module("lightgbm")
        np = importlib.import_module("numpy")
    except (ImportError, OSError) as exc:
        raise ResearchModelError(
            "LightGBM unavailable; install existing requirements-ml.lock"
        ) from exc
    matrix = initial._encoded(rows)
    actual = tuple(_float(label) for label in labels)
    try:
        data = lgb.Dataset(
            np.asarray(matrix, dtype=np.float64),
            label=np.asarray(actual, dtype=np.float64),
            feature_name=list(initial.encoded_feature_names),
            free_raw_data=True,
        )
        booster = lgb.train(lightgbm_parameters(config), data, num_boost_round=config.rounds)
        text = str(booster.model_to_string())
    except Exception as exc:
        raise ResearchModelError("bounded fusion CPU LightGBM training failed") from exc
    software = (
        ("python", platform.python_version()),
        ("model", "fusion-native-lightgbm-v1"),
    ) + tuple((name, version(name)) for name in ("lightgbm", "numpy", "scipy"))
    fitted = FittedFusionModel(
        config, training.training_hash, training.schema, state, Decimal(0), software, text
    )
    fitted._validate()
    return fitted
