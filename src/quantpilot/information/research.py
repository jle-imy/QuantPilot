"""Audited optional event-feature matrices; the M5 seven-column learner is unchanged."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal

from quantpilot.data.contracts import DateRange
from quantpilot.information.aggregate import InformationFeatures, aggregate_information
from quantpilot.information.clock import SyntheticInformationClock
from quantpilot.information.contracts import InformationError, PermissionState, SourceSpec
from quantpilot.information.store import InformationStore, information_as_of
from quantpilot.research.contracts import (
    ResearchDataset,
    ResearchFold,
    canonical_json,
    content_hash,
)
from quantpilot.research.dataset import audit_dataset
from quantpilot.research.splits import build_fold

SCHEMA = "information-research-v1"
DEFAULT_CLOCK = SyntheticInformationClock()
EVENT_COLUMNS = (
    "information_active_count",
    "information_net_score",
    "information_unknown_count",
    "information_pending_count",
    "information_withdrawn_count",
    "information_conflict_count",
    "information_ambiguous_count",
)


@dataclass(frozen=True, slots=True)
class InformationResearchRow:
    symbol: str
    feature_date: date
    decision_time: datetime
    feature_values: tuple[Decimal | None, ...]
    evidence: InformationFeatures

    @property
    def key(self) -> tuple[date, str]:
        return self.feature_date, self.symbol


@dataclass(frozen=True, slots=True)
class InformationResearchDataset:
    base: ResearchDataset
    store: InformationStore
    clock: SyntheticInformationClock
    window_seconds: int
    rows: tuple[InformationResearchRow, ...]
    schema_version: str = SCHEMA

    @property
    def columns(self) -> tuple[str, ...]:
        return self.base.feature_spec.columns + EVENT_COLUMNS

    @property
    def dataset_hash(self) -> str:
        # The source receipt log is retained for audit, but unused future events are not identity.
        return content_hash(
            (
                self.schema_version,
                self.base.dataset_hash,
                self.clock,
                self.window_seconds,
                self.columns,
                _used_sources(self.store, self.rows),
                self.rows,
            )
        )


@dataclass(frozen=True, slots=True)
class InformationResearchFold:
    base: ResearchFold
    training: tuple[InformationResearchRow, ...]
    evaluation: tuple[InformationResearchRow, ...]
    training_hash: str


def _used_sources(
    store: InformationStore, rows: tuple[InformationResearchRow, ...]
) -> tuple[SourceSpec, ...]:
    ids = {event_id for row in rows for event_id in row.evidence.used_event_ids}
    source_ids = {event.source_id for event in store.events if event.event_id in ids}
    return tuple(
        sorted(
            (source for source in store.sources if source.source_id in source_ids),
            key=lambda source: source.source_id,
        )
    )


def build_information_dataset(
    base: ResearchDataset,
    store: InformationStore,
    *,
    clock: SyntheticInformationClock = DEFAULT_CLOCK,
    window_seconds: int = 86400,
) -> InformationResearchDataset:
    """Recompute all original causal values, then join event rows at explicit decision times."""
    audit_dataset(base)
    if not isinstance(store, InformationStore) or not isinstance(clock, SyntheticInformationClock):
        raise InformationError("information dataset requires a validated store and clock")
    store.__post_init__()
    clock.__post_init__()
    if type(window_seconds) is not int or not 1 <= window_seconds <= 366 * 86400:
        raise InformationError("window_seconds must be an integer in 1..31622400")
    rows: list[InformationResearchRow] = []
    for sample in base.samples:
        at = clock.on_date(sample.feature_date)
        features = aggregate_information(
            information_as_of(store, at), sample.symbol, timedelta(seconds=window_seconds)
        )
        values = (
            Decimal(features.active_count),
            features.net_score,
            Decimal(features.unknown_count),
            Decimal(features.pending_count),
            Decimal(features.withdrawn_count),
            Decimal(features.conflict_count),
            Decimal(features.ambiguous_count),
        )
        rows.append(
            InformationResearchRow(
                sample.symbol, sample.feature_date, at, sample.feature_values + values, features
            )
        )
    if any(
        source.policy.training in (PermissionState.DENIED, PermissionState.PENDING)
        for source in _used_sources(store, tuple(rows))
    ):
        raise InformationError("source training permission is denied or unresolved")
    return InformationResearchDataset(base, store, clock, window_seconds, tuple(rows))


def audit_information_dataset(dataset: InformationResearchDataset) -> None:
    """Reject invented event values, future timestamps, omitted rows and changed base labels."""
    if not isinstance(dataset, InformationResearchDataset):
        raise InformationError("expected information research dataset")
    expected = build_information_dataset(
        dataset.base, dataset.store, clock=dataset.clock, window_seconds=dataset.window_seconds
    )
    if canonical_json(dataset) != canonical_json(expected):
        raise InformationError("information dataset differs from causal source reconstruction")


def build_information_fold(
    dataset: InformationResearchDataset,
    *,
    fold_id: str,
    role: str,
    train_start: date,
    evaluation_range: DateRange,
) -> InformationResearchFold:
    audit_information_dataset(dataset)
    base = build_fold(
        dataset.base,
        fold_id=fold_id,
        role=role,
        train_start=train_start,
        evaluation_range=evaluation_range,
    )
    rows = {row.key: row for row in dataset.rows}
    training = tuple(rows[sample.key] for sample in base.training.samples)
    evaluation = tuple(rows[sample.key] for sample in base.evaluation)
    identity = content_hash(
        (
            SCHEMA,
            base.training.training_hash,
            training,
            dataset.columns,
            dataset.clock,
            dataset.window_seconds,
            _used_sources(dataset.store, training),
        )
    )
    return InformationResearchFold(base, training, evaluation, identity)


def audit_information_fold(
    dataset: InformationResearchDataset, fold: InformationResearchFold
) -> None:
    if not isinstance(fold, InformationResearchFold):
        raise InformationError("expected information research fold")
    expected = build_information_fold(
        dataset,
        fold_id=fold.base.fold_id,
        role=fold.base.role,
        train_start=fold.base.train_start,
        evaluation_range=fold.base.evaluation_range,
    )
    if canonical_json(fold) != canonical_json(expected):
        raise InformationError("information fold differs from source partition")
