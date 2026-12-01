"""Closed schemas and fold-local input identities for fair synthetic ablations."""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from quantpilot.information.aggregate import InformationFeatures
from quantpilot.information.clock import SyntheticInformationClock
from quantpilot.information.contracts import PermissionState, SourceSpec, VisibleEvent, utc
from quantpilot.information.research import EVENT_COLUMNS, InformationResearchDataset
from quantpilot.research.contracts import (
    FEATURE_COLUMNS,
    FeatureRow,
    LabelSpec,
    ResearchFold,
    ResearchSample,
    ResearchValidationError,
    content_hash,
)

DISCLAIMER = "Synthetic Fusion Research Only — Not Real Market Evidence"
MODES = ("price", "information", "fusion")
ALL_COLUMNS = FEATURE_COLUMNS + EVENT_COLUMNS


class FusionError(ResearchValidationError):
    """Invalid fusion schema, causal evidence, common samples or experiment record."""


@dataclass(frozen=True, slots=True)
class ModelFeatureSchema:
    schema_id: str
    ordered_feature_names: tuple[str, ...]
    feature_types: tuple[str, ...]
    schema_version: str = "fusion-schema-v1"
    missing_value_policy: str = "train-mean-with-mask-v1"
    precision_policy: str = "finite-float-v1"
    information_as_of_policy: str = "synthetic-received-1600-v1"

    def __post_init__(self) -> None:
        names = {"price": FEATURE_COLUMNS, "information": EVENT_COLUMNS, "fusion": ALL_COLUMNS}
        if (
            type(self.schema_id) is not str
            or self.schema_id not in names
            or self.ordered_feature_names != names[self.schema_id]
            or self.feature_types != ("decimal_or_none",) * len(names[self.schema_id])
            or type(self.ordered_feature_names) is not tuple
            or type(self.feature_types) is not tuple
            or self.schema_version != "fusion-schema-v1"
            or self.missing_value_policy != "train-mean-with-mask-v1"
            or self.precision_policy != "finite-float-v1"
            or self.information_as_of_policy != "synthetic-received-1600-v1"
        ):
            raise FusionError("unregistered or altered model feature schema")

    @property
    def schema_hash(self) -> str:
        self.__post_init__()
        return content_hash(self)


def schema_for(mode: str) -> ModelFeatureSchema:
    if type(mode) is not str or mode not in MODES:
        raise FusionError("feature mode must be price, information or fusion")
    names = (
        FEATURE_COLUMNS
        if mode == "price"
        else EVENT_COLUMNS
        if mode == "information"
        else ALL_COLUMNS
    )
    return ModelFeatureSchema(mode, names, ("decimal_or_none",) * len(names))


@dataclass(frozen=True, slots=True)
class FeatureVector:
    schema: ModelFeatureSchema
    values: FeatureRow
    defined_mask: tuple[bool, ...]

    def __post_init__(self) -> None:
        if type(self.schema) is not ModelFeatureSchema:
            raise FusionError("vector requires registered schema")
        self.schema.__post_init__()
        if (
            type(self.values) is not tuple
            or len(self.values) != len(self.schema.ordered_feature_names)
            or any(
                v is not None and (type(v) is not Decimal or not v.is_finite()) for v in self.values
            )
            or type(self.defined_mask) is not tuple
            or any(type(v) is not bool for v in self.defined_mask)
            or self.defined_mask != tuple(v is not None for v in self.values)
        ):
            raise FusionError("feature values, mask and schema must agree")


@dataclass(frozen=True, slots=True)
class FusionSample:
    base: ResearchSample
    decision_at: datetime
    feature_values: FeatureRow
    event_evidence: tuple[VisibleEvent, ...]
    sources: tuple[SourceSpec, ...]
    information: InformationFeatures

    def __post_init__(self) -> None:
        if type(self.base) is not ResearchSample:
            raise FusionError("fusion sample requires original price sample")
        self.base.__post_init__()
        at = utc(self.decision_at)
        if at != utc(SyntheticInformationClock().on_date(self.base.feature_date)):
            raise FusionError("decision time must match the original synthetic close date")
        FeatureVector(
            schema_for("fusion"),
            self.feature_values,
            tuple(v is not None for v in self.feature_values),
        )
        if self.feature_values[:7] != self.base.feature_values:
            raise FusionError("original price features must remain unchanged")
        if type(self.event_evidence) is not tuple or type(self.sources) is not tuple:
            raise FusionError("evidence and sources require immutable tuples")
        for event in self.event_evidence:
            if type(event) is not VisibleEvent:
                raise FusionError("invalid visible event evidence")
            event.__post_init__()
            if utc(event.received_at) > at or any(utc(m.available_at) > at for m in event.mappings):
                raise FusionError("future information evidence")
            if event.repost is not None and utc(event.repost.known_at) > at:
                raise FusionError("future repost evidence")
        for source in self.sources:
            if type(source) is not SourceSpec:
                raise FusionError("invalid source evidence")
            source.__post_init__()
            if source.policy.training in (PermissionState.PENDING, PermissionState.DENIED):
                raise FusionError("used source training permission is denied or unresolved")
        if type(self.information) is not InformationFeatures:
            raise FusionError("invalid information feature evidence")
        if (
            self.information.as_of != self.decision_at
            or self.information.symbol != self.base.symbol
        ):
            raise FusionError("information time/symbol mismatch")

    @property
    def key(self) -> tuple[date, str]:
        return self.base.key

    def vector(self, schema: ModelFeatureSchema) -> FeatureVector:
        self.__post_init__()
        schema.__post_init__()
        values = tuple(
            self.feature_values[ALL_COLUMNS.index(name)] for name in schema.ordered_feature_names
        )
        return FeatureVector(schema, values, tuple(v is not None for v in values))

    def training_identity(self, schema: ModelFeatureSchema) -> object:
        info = (
            None
            if schema.schema_id == "price"
            else (
                self.event_evidence,
                self.sources,
                self.information.rule_version,
                self.information.window_seconds,
            )
        )
        return (
            self.key,
            self.decision_at,
            self.vector(schema),
            self.base.label,
            self.base.label_end,
            self.base.label_available_at,
            info,
        )


@dataclass(frozen=True, slots=True)
class FusionDataset:
    information: InformationResearchDataset
    samples: tuple[FusionSample, ...]
    version: str = "fusion-dataset-v1"

    @property
    def dataset_hash(self) -> str:
        return content_hash((self.version, self.information.dataset_hash, self.samples))


@dataclass(frozen=True, slots=True)
class FusionTrainingBatch:
    samples: tuple[FusionSample, ...]
    schema: ModelFeatureSchema
    label_spec: LabelSpec
    fit_cutoff: date

    def __post_init__(self) -> None:
        if type(self.schema) is not ModelFeatureSchema or type(self.label_spec) is not LabelSpec:
            raise FusionError("training requires schema and label specification")
        self.schema.__post_init__()
        self.label_spec.__post_init__()
        if (
            type(self.fit_cutoff) is not date
            or type(self.samples) is not tuple
            or not 1 <= len(self.samples) <= 2000
        ):
            raise FusionError("bounded nonempty training samples and date cutoff required")
        keys = []
        for sample in self.samples:
            if type(sample) is not FusionSample:
                raise FusionError("training requires fusion samples")
            sample.__post_init__()
            if (
                sample.base.label is None
                or sample.base.label_available_at is None
                or sample.base.label_available_at >= self.fit_cutoff
                or sample.base.feature_date >= self.fit_cutoff
            ):
                raise FusionError("training label unavailable strictly before cutoff")
            keys.append(sample.key)
        if keys != sorted(set(keys)):
            raise FusionError("training keys must be ordered and unique")

    @property
    def training_hash(self) -> str:
        self.__post_init__()
        return content_hash(
            (
                self.schema,
                self.label_spec,
                self.fit_cutoff,
                tuple(s.training_identity(self.schema) for s in self.samples),
            )
        )

    @property
    def vectors(self) -> tuple[FeatureVector, ...]:
        self.__post_init__()
        return tuple(s.vector(self.schema) for s in self.samples)


@dataclass(frozen=True, slots=True)
class FusionFold:
    base: ResearchFold
    training: tuple[FusionSample, ...]
    evaluation: tuple[FusionSample, ...]

    def batch(self, mode: str) -> FusionTrainingBatch:
        return FusionTrainingBatch(
            self.training,
            schema_for(mode),
            self.base.training.label_spec,
            self.base.training.fit_cutoff,
        )

    @property
    def common_sample_hash(self) -> str:
        return content_hash(
            (
                tuple((s.key, s.base.label) for s in self.training),
                tuple((s.key, s.base.label) for s in self.evaluation),
            )
        )
