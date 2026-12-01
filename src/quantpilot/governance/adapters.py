"""Strict opt-in consumers of existing M2/M5/M6/M7/M8 APIs; no provider or file I/O."""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Generic, TypeVar

from quantpilot.backtest.contracts import BacktestConfig
from quantpilot.backtest.engine import BacktestResult, run_backtest
from quantpilot.backtest.strategies import BuiltinStrategy
from quantpilot.data.cache.codec import encode_record
from quantpilot.data.cache.models import CacheRecord
from quantpilot.data.contracts import DateRange
from quantpilot.fusion.contracts import FusionDataset
from quantpilot.fusion.dataset import build_fusion_dataset, build_fusion_fold
from quantpilot.fusion.models import FittedFusionModel, fit_fusion_model
from quantpilot.governance.contracts import (
    DataClass,
    GovernanceError,
    IntendedUse,
    aware,
    text_field,
)
from quantpilot.governance.gate import GovernanceContext, require_access
from quantpilot.governance.lineage import (
    ArtifactKind,
    DataLineage,
    ResearchArtifactLineage,
    audit_lineage,
    input_references,
)
from quantpilot.information.clock import SyntheticInformationClock
from quantpilot.information.contracts import InformationSnapshot
from quantpilot.information.store import InformationStore, information_as_of
from quantpilot.research.contracts import (
    FeatureSpec,
    LabelSpec,
    ModelConfig,
    ResearchDataset,
    ResearchSource,
    content_hash,
)
from quantpilot.research.dataset import build_dataset
from quantpilot.research.models import FittedModel, fit_model
from quantpilot.research.splits import build_fold

T = TypeVar("T")
_LABEL = LabelSpec(1)
_STRATEGY = BuiltinStrategy()
_BACKTEST_CONFIG = BacktestConfig()


@dataclass(frozen=True, slots=True)
class GovernedArtifact(Generic[T]):
    value: T
    lineage: DataLineage
    artifact_id: str

    def __post_init__(self) -> None:
        if not isinstance(self.lineage, DataLineage):
            raise GovernanceError("governed artifact requires lineage")
        self.lineage.ancestors(self.artifact_id)


@dataclass(frozen=True, slots=True)
class PriceBinding:
    """Ordered per-observation assets, never a license inferred from a cache's existence."""

    symbol: str
    asset_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        text_field(self.symbol, "symbol")
        if not isinstance(self.asset_ids, tuple) or not self.asset_ids:
            raise GovernanceError("price binding requires an immutable asset list")
        for asset_id in self.asset_ids:
            text_field(asset_id, "asset_id")
        if len(set(self.asset_ids)) != len(self.asset_ids):
            raise GovernanceError("duplicate price binding")


@dataclass(frozen=True, slots=True)
class EventBinding:
    event_id: str
    asset_id: str

    def __post_init__(self) -> None:
        text_field(self.event_id, "event_id")
        text_field(self.asset_id, "asset_id")


def _prices(
    sources: tuple[ResearchSource, ...],
    bindings: tuple[PriceBinding, ...],
    context: GovernanceContext,
    as_of: datetime,
    use: IntendedUse,
    ends: dict[str, date] | None = None,
) -> tuple[str, ...]:
    if not isinstance(bindings, tuple) or any(not isinstance(b, PriceBinding) for b in bindings):
        raise GovernanceError("price bindings required")
    for binding in bindings:
        binding.__post_init__()
    by_symbol = {b.symbol: b for b in bindings}
    if len(by_symbol) != len(bindings) or set(by_symbol) != {
        str(s.data.request.symbol) for s in sources
    }:
        raise GovernanceError("exact source/binding coverage required")
    used = []
    for source in sources:
        source.__post_init__()
        symbol = str(source.data.request.symbol)
        ids = by_symbol[symbol].asset_ids
        if not isinstance(ids, tuple) or len(ids) != len(source.data.bars):
            raise GovernanceError("one immutable asset per price observation required")
        for bar, asset_id in zip(source.data.bars, ids, strict=True):
            if ends is not None and (symbol not in ends or bar.trade_date > ends[symbol]):
                continue
            asset = context.asset(asset_id)
            record = context.registry.get_current(asset.source_id, as_of)
            if (
                record is None
                or record.identity.provider_name != source.data.provider
                or record.identity.dataset_name != symbol
                or asset.data_class is not DataClass.SYNTHETIC
                or asset.content_hash != content_hash(bar)
            ):
                raise GovernanceError("price payload/source/classification binding mismatch")
            require_access(
                context,
                asset,
                use,
                as_of,
                historical_at=SyntheticInformationClock().on_date(bar.trade_date),
            )
            snapshot = next(s for s in context.snapshots if s.snapshot_id == asset.snapshot_id)
            if snapshot.evidence.economic_date != bar.trade_date:
                raise GovernanceError("price economic date mismatch")
            used.append(asset_id)
    if len(set(used)) != len(used):
        raise GovernanceError("duplicate observation asset binding")
    return tuple(used)


def _events(
    store: InformationStore,
    bindings: tuple[EventBinding, ...],
    context: GovernanceContext,
    as_of: datetime,
    use: IntendedUse,
    wanted: dict[str, datetime] | None = None,
) -> tuple[str, ...]:
    InformationStore(store.sources, store.events)
    if not isinstance(bindings, tuple) or any(not isinstance(b, EventBinding) for b in bindings):
        raise GovernanceError("event bindings required")
    for binding in bindings:
        binding.__post_init__()
    by_event = {b.event_id: b.asset_id for b in bindings}
    if len(by_event) != len(bindings) or set(by_event) != {e.event_id for e in store.events}:
        raise GovernanceError("exact receipt/binding coverage required")
    specs = {s.source_id: s for s in store.sources}
    used = []
    for event in store.events:
        if wanted is not None and event.event_id not in wanted:
            continue
        asset = context.asset(by_event[event.event_id])
        record = context.registry.get_current(asset.source_id, as_of)
        if (
            record is None
            or record.identity.dataset_name != event.source_id
            or record.identity.provider_name != specs[event.source_id].name
            or asset.data_class is not DataClass.SYNTHETIC
            or asset.content_hash != content_hash((specs[event.source_id], event))
            or asset.acquired_at != event.received_at
        ):
            raise GovernanceError("event payload/source/receipt binding mismatch")
        require_access(
            context,
            asset,
            use,
            as_of,
            historical_at=wanted[event.event_id] if wanted is not None else event.received_at,
        )
        used.append(asset.asset_id)
    if len(set(used)) != len(used):
        raise GovernanceError("duplicate event asset binding")
    return tuple(used)


def _lineage(
    context: GovernanceContext,
    asset_ids: tuple[str, ...],
    as_of: datetime,
    schema: tuple[str, ...],
    dataset_hash: str,
    training_hash: str | None = None,
    model_hash: str | None = None,
    fit_cutoff: date | None = None,
) -> DataLineage:
    nodes = []
    for asset_id in asset_ids:
        asset = context.asset(asset_id)
        nodes.append(
            ResearchArtifactLineage(
                "raw:" + asset_id,
                ArtifactKind.RAW,
                asset.content_hash,
                (),
                "receipt",
                "1",
                as_of,
                asset_id=asset_id,
                snapshot_id=asset.snapshot_id,
            )
        )
    roots = tuple(n.artifact_id for n in nodes)
    feature_hash = content_hash((input_references(nodes), schema, dataset_hash))
    nodes.append(
        ResearchArtifactLineage(
            "features:" + feature_hash,
            ArtifactKind.FEATURES,
            feature_hash,
            roots,
            "source-derived-features",
            "m5-m7-m8-v1",
            as_of,
            feature_schema=schema,
        )
    )
    nodes.append(
        ResearchArtifactLineage(
            "dataset:" + dataset_hash,
            ArtifactKind.DATASET,
            dataset_hash,
            (nodes[-1].artifact_id,),
            "source-audited-dataset",
            "1",
            as_of,
            feature_schema=schema,
            dataset_hash=dataset_hash,
        )
    )
    if training_hash is not None:
        nodes.append(
            ResearchArtifactLineage(
                "fold:" + training_hash,
                ArtifactKind.FOLD,
                training_hash,
                (nodes[-1].artifact_id,),
                "strict-label-cutoff",
                "1",
                as_of,
                feature_schema=schema,
                dataset_hash=dataset_hash,
                training_hash=training_hash,
                fit_cutoff=fit_cutoff,
            )
        )
    if model_hash is not None:
        nodes.append(
            ResearchArtifactLineage(
                "model:" + model_hash,
                ArtifactKind.MODEL,
                model_hash,
                (nodes[-1].artifact_id,),
                "fit-training-only",
                "1",
                as_of,
                training_hash=training_hash,
                model_id=model_hash,
                fit_cutoff=fit_cutoff,
            )
        )
    return DataLineage(tuple(nodes))


def admit_cache_record(
    record: CacheRecord,
    asset_id: str,
    context: GovernanceContext,
    as_of: datetime,
    *,
    use: IntendedUse = IntendedUse.CACHE,
) -> CacheRecord:
    """Authorize an exact supplied M2 record; never read, refresh or rewrite a cache."""
    encode_record(record)
    asset = context.asset(asset_id)
    source = context.registry.get_current(asset.source_id, as_of)
    if (
        source is None
        or source.identity.provider_name != record.identity.source
        or source.identity.source_version != record.identity.provider_version
        or asset.content_hash != content_hash(record)
        or asset.acquired_at != record.observed_at
        or (asset.data_class is DataClass.SYNTHETIC) != record.identity.is_synthetic
    ):
        raise GovernanceError("cache source/revision/content binding mismatch")
    require_access(context, asset, use, as_of)
    return record


def build_governed_dataset(
    sources: tuple[ResearchSource, ...],
    bindings: tuple[PriceBinding, ...],
    context: GovernanceContext,
    as_of: datetime,
    *,
    label_spec: LabelSpec = _LABEL,
) -> GovernedArtifact[ResearchDataset]:
    ids = _prices(sources, bindings, context, as_of, IntendedUse.RESEARCH)
    dataset = build_dataset(sources, label_spec=label_spec)
    lineage = _lineage(context, ids, as_of, dataset.feature_spec.columns, dataset.dataset_hash)
    return GovernedArtifact(dataset, lineage, lineage.nodes[-1].artifact_id)


def query_governed_information(
    store: InformationStore,
    bindings: tuple[EventBinding, ...],
    context: GovernanceContext,
    as_of: datetime,
    historical_at: datetime,
) -> InformationSnapshot:
    at = aware(historical_at)
    if at > aware(as_of, "as_of"):
        raise GovernanceError("historical_time_after_operation")
    wanted = {e.event_id: historical_at for e in store.events if aware(e.received_at) <= at}
    _events(store, bindings, context, as_of, IntendedUse.RESEARCH, wanted)
    return information_as_of(store, historical_at)


def build_governed_fusion(
    sources: tuple[ResearchSource, ...],
    price_bindings: tuple[PriceBinding, ...],
    store: InformationStore,
    event_bindings: tuple[EventBinding, ...],
    context: GovernanceContext,
    as_of: datetime,
    *,
    label_spec: LabelSpec = _LABEL,
) -> GovernedArtifact[FusionDataset]:
    prices = _prices(sources, price_bindings, context, as_of, IntendedUse.RESEARCH)
    events = _events(store, event_bindings, context, as_of, IntendedUse.RESEARCH)
    base = build_dataset(sources, label_spec=label_spec)
    dataset = build_fusion_dataset(base, store)
    from quantpilot.fusion.contracts import schema_for

    lineage = _lineage(
        context,
        prices + events,
        as_of,
        schema_for("fusion").ordered_feature_names,
        dataset.dataset_hash,
    )
    return GovernedArtifact(dataset, lineage, lineage.nodes[-1].artifact_id)


def fit_governed_model(
    sources: tuple[ResearchSource, ...],
    bindings: tuple[PriceBinding, ...],
    context: GovernanceContext,
    as_of: datetime,
    *,
    train_start: date,
    evaluation_range: DateRange,
    config: ModelConfig,
    label_spec: LabelSpec = _LABEL,
) -> GovernedArtifact[FittedModel]:
    base = build_governed_dataset(sources, bindings, context, as_of, label_spec=label_spec).value
    fold = build_fold(
        base,
        fold_id="governed",
        role="validation",
        train_start=train_start,
        evaluation_range=evaluation_range,
    )
    ends: dict[str, date] = {}
    for row in fold.training.samples:
        assert row.label_end is not None
        ends[row.symbol] = max(ends.get(row.symbol, row.label_end), row.label_end)
    ids = _prices(sources, bindings, context, as_of, IntendedUse.TRAIN, ends)
    for asset_id in ids:
        require_access(context, context.asset(asset_id), IntendedUse.DERIVED, as_of)
    model = fit_model(fold.training, config)
    # Bind only the selected fold and its source prefixes, never the full future dataset.
    selected_hash = content_hash((fold.training.training_hash, ids))
    lineage = _lineage(
        context,
        ids,
        as_of,
        base.feature_spec.columns,
        selected_hash,
        fold.training.training_hash,
        model.model_hash,
        fold.training.fit_cutoff,
    )
    return GovernedArtifact(model, lineage, lineage.nodes[-1].artifact_id)


def fit_governed_fusion(
    sources: tuple[ResearchSource, ...],
    price_bindings: tuple[PriceBinding, ...],
    store: InformationStore,
    event_bindings: tuple[EventBinding, ...],
    context: GovernanceContext,
    as_of: datetime,
    *,
    train_start: date,
    evaluation_range: DateRange,
    config: ModelConfig,
    mode: str = "fusion",
) -> GovernedArtifact[FittedFusionModel]:
    dataset = build_governed_fusion(
        sources, price_bindings, store, event_bindings, context, as_of
    ).value
    fold = build_fusion_fold(
        dataset,
        fold_id="governed",
        role="validation",
        train_start=train_start,
        evaluation_range=evaluation_range,
    )
    batch = fold.batch(mode)
    ends: dict[str, date] = {}
    wanted: dict[str, datetime] = {}
    for row in fold.training:
        assert row.base.label_end is not None
        ends[row.base.symbol] = max(
            ends.get(row.base.symbol, row.base.label_end), row.base.label_end
        )
        if mode != "price":
            for event in row.event_evidence:
                wanted[event.event_id] = min(
                    wanted.get(event.event_id, row.decision_at), row.decision_at
                )
    prices = _prices(sources, price_bindings, context, as_of, IntendedUse.TRAIN, ends)
    events = _events(store, event_bindings, context, as_of, IntendedUse.TRAIN, wanted)
    ids = prices + events
    for asset_id in ids:
        require_access(context, context.asset(asset_id), IntendedUse.DERIVED, as_of)
    model = fit_fusion_model(batch, config)
    lineage = _lineage(
        context,
        ids,
        as_of,
        batch.schema.ordered_feature_names,
        content_hash((batch.training_hash, ids)),
        batch.training_hash,
        model.model_hash,
        batch.fit_cutoff,
    )
    return GovernedArtifact(model, lineage, lineage.nodes[-1].artifact_id)


def run_governed_backtest(
    sources: tuple[ResearchSource, ...],
    bindings: tuple[PriceBinding, ...],
    context: GovernanceContext,
    as_of: datetime,
    *,
    strategy: BuiltinStrategy = _STRATEGY,
    config: BacktestConfig = _BACKTEST_CONFIG,
) -> GovernedArtifact[BacktestResult]:
    """Support only the existing bounded builtin strategies; no caller callback bypass."""
    if type(strategy) is not BuiltinStrategy or strategy.kind == "prediction":
        raise GovernanceError("governed backtest requires a builtin non-prediction strategy")
    ids = _prices(sources, bindings, context, as_of, IntendedUse.RESEARCH)
    result = run_backtest(sources, strategy, config)
    raw = _lineage(context, ids, as_of, FeatureSpec().columns, result.input_hash).nodes[:-2]
    run_id = result.run_id
    node = ResearchArtifactLineage(
        "backtest:" + run_id,
        ArtifactKind.BACKTEST,
        content_hash((run_id, input_references(raw))),
        tuple(n.artifact_id for n in raw),
        "m6-unchanged-engine",
        "1",
        as_of,
        run_id=run_id,
    )
    lineage = DataLineage((*raw, node))
    return GovernedArtifact(result, lineage, node.artifact_id)


def predict_governed_model(
    fitted: GovernedArtifact[FittedModel],
    sources: tuple[ResearchSource, ...],
    bindings: tuple[PriceBinding, ...],
    context: GovernanceContext,
    as_of: datetime,
    *,
    prediction_date: date,
) -> GovernedArtifact[tuple[tuple[str, date, Decimal], ...]]:
    """Predict an exact date from audited source prefixes, preserving model and input lineage."""
    if not isinstance(fitted, GovernedArtifact) or not isinstance(fitted.value, FittedModel):
        raise GovernanceError("a governed M5 fitted model is required")
    ancestry = fitted.lineage.ancestors(fitted.artifact_id)
    model_node = ancestry[-1]
    if (
        model_node.kind is not ArtifactKind.MODEL
        or model_node.model_id != fitted.value.model_hash
        or model_node.training_hash != fitted.value.training_hash
    ):
        raise GovernanceError("model payload differs from its lineage")
    if type(prediction_date) is not date or model_node.fit_cutoff is None:
        raise GovernanceError("explicit prediction date and fit cutoff required")
    if prediction_date < model_node.fit_cutoff:
        raise GovernanceError("prediction precedes model fit cutoff")
    if not audit_lineage(
        fitted.lineage, context, fitted.artifact_id, IntendedUse.RESEARCH, as_of
    ).allowed:
        raise GovernanceError("model lineage permission rejected")
    built = build_governed_dataset(sources, bindings, context, as_of)
    rows = tuple(s for s in built.value.samples if s.feature_date == prediction_date)
    if not rows:
        raise GovernanceError("prediction date has no observations")
    ends = {row.symbol: prediction_date for row in rows}
    ids = _prices(sources, bindings, context, as_of, IntendedUse.RESEARCH, ends)
    selected_hash = content_hash(tuple((s.key, s.feature_values) for s in rows))
    inputs = _lineage(context, ids, as_of, fitted.value.feature_spec.columns, selected_hash)
    predicted = fitted.value.predict(tuple(s.feature_values for s in rows))
    result = tuple(
        (row.symbol, row.feature_date, value) for row, value in zip(rows, predicted, strict=True)
    )
    run_id = content_hash((fitted.value.model_hash, selected_hash, result))
    by_id = {node.artifact_id: node for node in ancestry}
    for node in inputs.nodes:
        if node.artifact_id in by_id and by_id[node.artifact_id] != node:
            if node.kind is not ArtifactKind.RAW:
                raise GovernanceError("conflicting prediction lineage")
        else:
            by_id[node.artifact_id] = node
    node = ResearchArtifactLineage(
        "prediction:" + run_id,
        ArtifactKind.PREDICTION,
        run_id,
        (fitted.artifact_id, inputs.nodes[-1].artifact_id),
        "m5-source-bound-predict",
        "1",
        as_of,
        dataset_hash=selected_hash,
        model_id=fitted.value.model_hash,
        run_id=run_id,
    )
    lineage = DataLineage((*by_id.values(), node))
    return GovernedArtifact(result, lineage, node.artifact_id)
