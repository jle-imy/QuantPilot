"""Versioned, immutable synthetic research contracts with strict date boundaries."""

import hashlib
import json
import math
from dataclasses import dataclass, fields, is_dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum

from quantpilot.data.contracts import Adjustment, DailyBarsResult, DateRange, StockSymbol
from quantpilot.data.quality import revalidate_result
from quantpilot.data.serialization import daily_result_as_dict
from quantpilot.errors import DataValidationError, QuantPilotError
from quantpilot.indicators.contracts import InputProvenance, revalidate_provenance

DISCLAIMER = "Synthetic Research Only — Not Real Market Evidence"
VERSION = "1"
DECISION_RULE = "synthetic_after_close_v1"
FEATURE_COLUMNS = (
    "ma5_ratio",
    "ema12_ratio",
    "macd_dif_ratio",
    "macd_signal_ratio",
    "macd_hist_ratio",
    "rsi14",
    "return1",
)
FeatureRow = tuple[Decimal | None, ...]


class ResearchValidationError(DataValidationError):
    """Research inputs violate the frozen numerical or temporal contract."""


class ResearchModelError(QuantPilotError):
    """An optional model is unavailable or fails its bounded fit/predict operation."""


def json_value(value: object) -> object:
    """Canonical JSON-compatible values, preserving Decimal text and date semantics."""
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ResearchValidationError("nonfinite Decimal cannot be serialized")
        return str(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if is_dataclass(value) and not isinstance(value, type):
        return {field.name: json_value(getattr(value, field.name)) for field in fields(value)}
    if isinstance(value, dict):
        if not all(isinstance(key, str) for key in value):
            raise ResearchValidationError("JSON object keys must be strings")
        return {key: json_value(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [json_value(item) for item in value]
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float) and math.isfinite(value):
        return value
    raise ResearchValidationError(f"unsupported JSON value: {type(value).__name__}")


def canonical_json(value: object) -> str:
    """Stable compact encoding shared by identities and strict run records."""
    return json.dumps(
        json_value(value), ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def content_hash(value: object) -> str:
    """SHA-256 is content identity, not authentication or a rights assertion."""
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def check_date(value: date, name: str) -> None:
    """Reject datetime subclasses and implicit string date conversions."""
    if type(value) is not date:
        raise ResearchValidationError(f"{name} must be a date without time")


@dataclass(frozen=True, slots=True)
class FeatureSpec:
    columns: tuple[str, ...] = FEATURE_COLUMNS
    version: str = VERSION

    def __post_init__(self) -> None:
        if (
            not isinstance(self.columns, tuple)
            or not self.columns
            or any(type(c) is not str or c not in FEATURE_COLUMNS for c in self.columns)
            or len(set(self.columns)) != len(self.columns)
            or self.version != VERSION
        ):
            raise ResearchValidationError("features must be a unique ordered approved v1 subset")


@dataclass(frozen=True, slots=True)
class LabelSpec:
    horizon: int = 5
    version: str = VERSION

    def __post_init__(self) -> None:
        if type(self.horizon) is not int or not 1 <= self.horizon <= 100 or self.version != VERSION:
            raise ResearchValidationError("label v1 horizon must be 1..100 observations")


@dataclass(frozen=True, slots=True)
class ResearchSource:
    data: DailyBarsResult
    provenance: InputProvenance = InputProvenance()

    def __post_init__(self) -> None:
        data = revalidate_result(self.data)
        if not data.is_synthetic or data.request.adjustment is not Adjustment.NONE:
            raise ResearchValidationError("M5 accepts synthetic unadjusted data only")
        if not data.bars or len(data.bars) > 5000:
            raise ResearchValidationError("each research source requires 1..5000 observations")
        object.__setattr__(self, "data", data)
        object.__setattr__(self, "provenance", revalidate_provenance(self.provenance))


@dataclass(frozen=True, slots=True)
class ResearchSample:
    symbol: str
    feature_date: date
    feature_values: FeatureRow
    label: Decimal | None
    label_end: date | None
    label_available_at: date | None
    feature_latest_date: date
    decision_rule: str = DECISION_RULE

    def __post_init__(self) -> None:
        StockSymbol.parse(self.symbol)
        check_date(self.feature_date, "feature_date")
        check_date(self.feature_latest_date, "feature_latest_date")
        if self.feature_latest_date != self.feature_date or self.decision_rule != DECISION_RULE:
            raise ResearchValidationError("unapproved feature availability or decision rule")
        if not isinstance(self.feature_values, tuple) or not self.feature_values:
            raise ResearchValidationError("feature values must be a nonempty tuple")
        if any(
            v is not None and (not isinstance(v, Decimal) or not v.is_finite())
            for v in self.feature_values
        ):
            raise ResearchValidationError("features require finite Decimal or None")
        if self.label is None:
            if self.label_end is not None or self.label_available_at is not None:
                raise ResearchValidationError("undefined label cannot have availability dates")
        else:
            if not isinstance(self.label, Decimal) or not self.label.is_finite():
                raise ResearchValidationError("label must be finite Decimal or None")
            if self.label_end is None or self.label_available_at is None:
                raise ResearchValidationError("defined label requires end and availability")
            check_date(self.label_end, "label_end")
            check_date(self.label_available_at, "label_available_at")
            if self.label_end <= self.feature_date or self.label_available_at != self.label_end:
                raise ResearchValidationError("label must end after feature date under v1 rule")

    @property
    def key(self) -> tuple[date, str]:
        """Joint chronological ordering, never a pooled label offset."""
        return self.feature_date, self.symbol

    @property
    def label_start(self) -> date:
        """The denominator close belongs to the feature observation."""
        return self.feature_date

    @property
    def feature_defined_mask(self) -> tuple[bool, ...]:
        """No independent mutable mask can disagree with actual values."""
        return tuple(value is not None for value in self.feature_values)


def checked_samples(samples: tuple[ResearchSample, ...], spec: FeatureSpec) -> None:
    """Deeply check rows, dimensions, ordering and identities without reordering inputs."""
    if not isinstance(spec, FeatureSpec):
        raise ResearchValidationError("feature_spec must be FeatureSpec")
    FeatureSpec(spec.columns, spec.version)
    if not isinstance(samples, tuple) or len(samples) > 20000:
        raise ResearchValidationError("samples must be a tuple of at most 20000 rows")
    previous: tuple[date, str] | None = None
    for sample in samples:
        if not isinstance(sample, ResearchSample):
            raise ResearchValidationError("samples must contain ResearchSample")
        ResearchSample(
            sample.symbol,
            sample.feature_date,
            sample.feature_values,
            sample.label,
            sample.label_end,
            sample.label_available_at,
            sample.feature_latest_date,
            sample.decision_rule,
        )
        if len(sample.feature_values) != len(spec.columns):
            raise ResearchValidationError("feature dimension does not match schema")
        if previous is not None and sample.key <= previous:
            raise ResearchValidationError("samples must be chronological and unique")
        previous = sample.key


@dataclass(frozen=True, slots=True)
class ResearchDataset:
    sources: tuple[ResearchSource, ...]
    feature_spec: FeatureSpec
    label_spec: LabelSpec
    samples: tuple[ResearchSample, ...]
    version: str = VERSION

    def __post_init__(self) -> None:
        if not isinstance(self.sources, tuple) or not 1 <= len(self.sources) <= 4:
            raise ResearchValidationError("dataset requires 1..4 sources")
        if any(not isinstance(source, ResearchSource) for source in self.sources):
            raise ResearchValidationError("dataset sources require ResearchSource")
        if not isinstance(self.feature_spec, FeatureSpec) or not isinstance(
            self.label_spec, LabelSpec
        ):
            raise ResearchValidationError("dataset requires feature and label specifications")
        sources = tuple(ResearchSource(s.data, s.provenance) for s in self.sources)
        symbols = tuple(str(s.data.request.symbol) for s in sources)
        if symbols != tuple(sorted(set(symbols))):
            raise ResearchValidationError("sources must be sorted and unique by symbol")
        object.__setattr__(self, "sources", sources)
        FeatureSpec(self.feature_spec.columns, self.feature_spec.version)
        LabelSpec(self.label_spec.horizon, self.label_spec.version)
        checked_samples(self.samples, self.feature_spec)
        expected_keys = sorted(
            (bar.trade_date, str(source.data.request.symbol))
            for source in sources
            for bar in source.data.bars
        )
        if [s.key for s in self.samples] != expected_keys or self.version != VERSION:
            raise ResearchValidationError("dataset coverage or version mismatch")

    @property
    def manifest(self) -> dict[str, object]:
        """Source metadata and definitions; observed_at never authenticates historical knowledge."""
        return {
            "dataset_version": self.version,
            "feature_spec": json_value(self.feature_spec),
            "label_spec": json_value(self.label_spec),
            "decision_rule": DECISION_RULE,
            "is_synthetic": True,
            "historical_availability": "unknown",
            "disclaimer": DISCLAIMER,
            "sources": [
                {
                    "request": json_value(s.data.request),
                    "source": s.data.provider,
                    "input_hash": content_hash(daily_result_as_dict(s.data)),
                    "provenance": json_value(s.provenance),
                    "is_synthetic": True,
                    "adjustment_as_of": None,
                }
                for s in self.sources
            ],
        }

    @property
    def dataset_hash(self) -> str:
        """Full snapshot identity including label revisions and raw Decimal scale."""
        return content_hash({"manifest": self.manifest, "samples": self.samples})


@dataclass(frozen=True, slots=True)
class SplitPlan:
    train_start: date
    validation_ranges: tuple[DateRange, ...]
    test_range: DateRange

    def __post_init__(self) -> None:
        check_date(self.train_start, "train_start")
        if (
            not isinstance(self.validation_ranges, tuple)
            or not 1 <= len(self.validation_ranges) <= 10
        ):
            raise ResearchValidationError("plan requires 1..10 validation folds")
        previous = self.train_start
        for window in (*self.validation_ranges, self.test_range):
            if not isinstance(window, DateRange):
                raise ResearchValidationError("split windows must be DateRange")
            DateRange(window.start, window.end)
            if window.start <= previous:
                raise ResearchValidationError(
                    "folds/test must be ordered, disjoint and after train"
                )
            previous = window.end


@dataclass(frozen=True, slots=True)
class ExcludedSample:
    symbol: str
    feature_date: date
    reason: str

    def __post_init__(self) -> None:
        StockSymbol.parse(self.symbol)
        check_date(self.feature_date, "excluded feature_date")
        if self.reason not in ("warmup", "undefined_label", "cross_boundary"):
            raise ResearchValidationError("unknown exclusion reason")


@dataclass(frozen=True, slots=True)
class TrainingBatch:
    samples: tuple[ResearchSample, ...]
    feature_spec: FeatureSpec
    label_spec: LabelSpec
    fit_cutoff: date

    def __post_init__(self) -> None:
        check_date(self.fit_cutoff, "fit_cutoff")
        checked_samples(self.samples, self.feature_spec)
        if not isinstance(self.label_spec, LabelSpec):
            raise ResearchValidationError("label_spec must be LabelSpec")
        LabelSpec(self.label_spec.horizon, self.label_spec.version)
        if not self.samples:
            raise ResearchValidationError("training set is empty after temporal exclusions")
        for sample in self.samples:
            if (
                sample.feature_date >= self.fit_cutoff
                or sample.label_available_at is None
                or sample.label_available_at >= self.fit_cutoff
                or sample.label is None
            ):
                raise ResearchValidationError("training label is unavailable before fit_cutoff")

    @property
    def training_hash(self) -> str:
        """Actual training payload only, independent of unused future source rows."""
        return content_hash(
            {
                "samples": self.samples,
                "features": self.feature_spec,
                "label": self.label_spec,
                "fit_cutoff": self.fit_cutoff,
            }
        )


@dataclass(frozen=True, slots=True)
class ResearchFold:
    fold_id: str
    role: str
    train_start: date
    evaluation_range: DateRange
    training: TrainingBatch
    evaluation: tuple[ResearchSample, ...]
    excluded_train: tuple[ExcludedSample, ...] = ()
    excluded_evaluation: tuple[ExcludedSample, ...] = ()

    def __post_init__(self) -> None:
        if (
            not isinstance(self.fold_id, str)
            or not self.fold_id
            or self.role not in ("validation", "test")
        ):
            raise ResearchValidationError("invalid fold identity or role")
        check_date(self.train_start, "train_start")
        if not isinstance(self.evaluation_range, DateRange) or not isinstance(
            self.training, TrainingBatch
        ):
            raise ResearchValidationError("fold requires a date range and training batch")
        DateRange(self.evaluation_range.start, self.evaluation_range.end)
        batch = self.training
        TrainingBatch(batch.samples, batch.feature_spec, batch.label_spec, batch.fit_cutoff)
        checked_samples(self.evaluation, batch.feature_spec)
        if batch.fit_cutoff != self.evaluation_range.start or not self.evaluation:
            raise ResearchValidationError("invalid cutoff or empty evaluation")
        if any(s.feature_date < self.train_start for s in batch.samples):
            raise ResearchValidationError("training precedes declared start")
        for sample in self.evaluation:
            if (
                not self.evaluation_range.start <= sample.feature_date <= self.evaluation_range.end
                or sample.label_end is None
                or sample.label_end > self.evaluation_range.end
            ):
                raise ResearchValidationError("evaluation label crosses its declared range")
        for excluded in (self.excluded_train, self.excluded_evaluation):
            if not isinstance(excluded, tuple):
                raise ResearchValidationError("exclusions must be immutable")
            for row in excluded:
                if not isinstance(row, ExcludedSample):
                    raise ResearchValidationError("invalid exclusion record")
                ExcludedSample(row.symbol, row.feature_date, row.reason)


class ModelKind(StrEnum):
    ZERO = "zero"
    MEAN = "mean"
    LIGHTGBM = "lightgbm"


@dataclass(frozen=True, slots=True)
class ModelConfig:
    kind: ModelKind = ModelKind.ZERO
    seed: int = 20261113
    rounds: int = 40
    learning_rate: float = 0.05
    num_leaves: int = 15
    max_depth: int = 4
    min_data_in_leaf: int = 8
    threads: int = 1

    def __post_init__(self) -> None:
        if not isinstance(self.kind, ModelKind):
            raise ResearchValidationError("model kind must use ModelKind")
        for name, value, low, high in (
            ("seed", self.seed, 0, 2147483647),
            ("rounds", self.rounds, 1, 200),
            ("num_leaves", self.num_leaves, 2, 31),
            ("max_depth", self.max_depth, 1, 6),
            ("min_data_in_leaf", self.min_data_in_leaf, 1, 100),
            ("threads", self.threads, 1, 1),
        ):
            if type(value) is not int or not low <= value <= high:
                raise ResearchValidationError(f"{name} must be an integer in {low}..{high}")
        if type(self.learning_rate) is not float or not 0 < self.learning_rate <= 1:
            raise ResearchValidationError("learning_rate must be a finite float in (0,1]")
        if self.num_leaves > 2**self.max_depth:
            raise ResearchValidationError("num_leaves cannot exceed 2**max_depth")
