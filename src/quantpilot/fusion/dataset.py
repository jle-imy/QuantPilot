"""Common source-audited samples; feature modes never select different rows."""

from datetime import date

from quantpilot.data.contracts import DateRange
from quantpilot.fusion.contracts import FusionDataset, FusionError, FusionFold, FusionSample
from quantpilot.information.contracts import VisibleEvent
from quantpilot.information.research import build_information_dataset
from quantpilot.information.store import InformationStore, information_as_of
from quantpilot.research.contracts import FEATURE_COLUMNS, ResearchDataset, canonical_json
from quantpilot.research.splits import build_fold


def build_fusion_dataset(
    base: ResearchDataset, store: InformationStore, *, window_seconds: int = 86400
) -> FusionDataset:
    if not isinstance(base, ResearchDataset) or base.feature_spec.columns != FEATURE_COLUMNS:
        raise FusionError("fusion requires the complete original seven price features")
    if len(base.samples) > 2000:
        raise FusionError("fusion dataset exceeds 2000 common rows")
    information = build_information_dataset(base, store, window_seconds=window_seconds)
    source_index = {source.source_id: source for source in store.sources}
    samples = []
    for original, row in zip(base.samples, information.rows, strict=True):
        evidence: tuple[VisibleEvent, ...] = ()
        if row.evidence.used_event_ids:
            visible = information_as_of(store, row.decision_time)
            wanted = set(row.evidence.used_event_ids)
            by_key = {event.key: event for event in visible.events}
            # Explicit repost ancestry is a used dedup fact, even if outside the scoring window.
            for event in visible.events:
                if event.event_id in wanted:
                    while event.repost is not None:
                        event = by_key[event.repost.key]
                        wanted.add(event.event_id)
            evidence = tuple(event for event in visible.events if event.event_id in wanted)
        sources = tuple(
            source_index[key] for key in sorted({event.source_id for event in evidence})
        )
        samples.append(
            FusionSample(
                original, row.decision_time, row.feature_values, evidence, sources, row.evidence
            )
        )
    return FusionDataset(information, tuple(samples))


def audit_fusion_dataset(dataset: FusionDataset) -> None:
    if type(dataset) is not FusionDataset:
        raise FusionError("expected fusion dataset")
    expected = build_fusion_dataset(
        dataset.information.base,
        dataset.information.store,
        window_seconds=dataset.information.window_seconds,
    )
    if canonical_json(dataset) != canonical_json(expected):
        raise FusionError("fusion dataset differs from causal source reconstruction")


def _partition(
    dataset: FusionDataset,
    *,
    fold_id: str,
    role: str,
    train_start: date,
    evaluation_range: DateRange,
) -> FusionFold:
    """Internal runner path after one complete source audit; M5 partition still revalidated."""
    base = build_fold(
        dataset.information.base,
        fold_id=fold_id,
        role=role,
        train_start=train_start,
        evaluation_range=evaluation_range,
    )
    rows = {row.key: row for row in dataset.samples}
    return FusionFold(
        base,
        tuple(rows[s.key] for s in base.training.samples),
        tuple(rows[s.key] for s in base.evaluation),
    )


def build_fusion_fold(
    dataset: FusionDataset,
    *,
    fold_id: str,
    role: str,
    train_start: date,
    evaluation_range: DateRange,
) -> FusionFold:
    audit_fusion_dataset(dataset)
    return _partition(
        dataset,
        fold_id=fold_id,
        role=role,
        train_start=train_start,
        evaluation_range=evaluation_range,
    )


def audit_fusion_fold(dataset: FusionDataset, fold: FusionFold) -> None:
    if type(fold) is not FusionFold:
        raise FusionError("expected fusion fold")
    expected = build_fusion_fold(
        dataset,
        fold_id=fold.base.fold_id,
        role=fold.base.role,
        train_start=fold.base.train_start,
        evaluation_range=fold.base.evaluation_range,
    )
    if canonical_json(fold) != canonical_json(expected):
        raise FusionError("fusion fold differs from common source partition")
