"""Bounded lineage DAGs retaining exact snapshots and every transformation boundary."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum

from quantpilot.governance.contracts import (
    Decision,
    GovernanceError,
    IntendedUse,
    aware,
    combine_decisions,
    digest_field,
    text_field,
)
from quantpilot.governance.gate import GovernanceContext, evaluate_data_access
from quantpilot.governance.sources import evaluate_source_access
from quantpilot.research.contracts import content_hash


class ArtifactKind(StrEnum):
    RAW = "raw"
    FEATURES = "features"
    DATASET = "dataset"
    FOLD = "fold"
    MODEL = "model"
    PREDICTION = "prediction"
    BACKTEST = "backtest"


@dataclass(frozen=True, slots=True)
class ResearchArtifactLineage:
    artifact_id: str
    kind: ArtifactKind
    content_hash: str
    parents: tuple[str, ...]
    transformation: str
    version: str
    created_at: datetime
    asset_id: str | None = None
    snapshot_id: str | None = None
    feature_schema: tuple[str, ...] = ()
    dataset_hash: str | None = None
    training_hash: str | None = None
    model_id: str | None = None
    run_id: str | None = None
    fit_cutoff: date | None = None

    def __post_init__(self) -> None:
        for name in ("artifact_id", "transformation", "version"):
            text_field(getattr(self, name), name)
        digest_field(self.content_hash, "content_hash")
        aware(self.created_at, "created_at")
        if not isinstance(self.kind, ArtifactKind) or not isinstance(self.parents, tuple):
            raise GovernanceError("invalid lineage kind/parents")
        if len(set(self.parents)) != len(self.parents) or self.artifact_id in self.parents:
            raise GovernanceError("duplicate or self-referential lineage parent")
        for parent in self.parents:
            text_field(parent, "parent")
        if not isinstance(self.feature_schema, tuple):
            raise GovernanceError("feature_schema must be a tuple")
        for column in self.feature_schema:
            text_field(column, "feature column")
        for name in ("snapshot_id", "dataset_hash", "training_hash", "model_id", "run_id"):
            if getattr(self, name) is not None:
                digest_field(getattr(self, name), name)
        if self.kind is ArtifactKind.RAW:
            if self.parents or self.asset_id is None or self.snapshot_id is None:
                raise GovernanceError("raw lineage requires exact asset and snapshot, no parents")
            text_field(self.asset_id, "asset_id")
            if self.artifact_id != "raw:" + self.asset_id:
                raise GovernanceError("raw lineage identity differs from its registered asset")
        elif not self.parents or self.asset_id is not None or self.snapshot_id is not None:
            raise GovernanceError("derived lineage requires parents, not a fabricated raw identity")
        if self.kind in (ArtifactKind.FEATURES, ArtifactKind.DATASET, ArtifactKind.FOLD):
            if not self.feature_schema:
                raise GovernanceError("feature schema missing")
        if self.kind in (ArtifactKind.DATASET, ArtifactKind.FOLD) and self.dataset_hash is None:
            raise GovernanceError("dataset hash missing")
        if self.kind in (ArtifactKind.FOLD, ArtifactKind.MODEL) and self.training_hash is None:
            raise GovernanceError("training fold hash missing")
        if (
            self.kind in (ArtifactKind.FOLD, ArtifactKind.MODEL)
            and type(self.fit_cutoff) is not date
        ):
            raise GovernanceError("simulated fit cutoff missing")
        if self.kind is ArtifactKind.MODEL and self.model_id is None:
            raise GovernanceError("model identity missing")
        if self.kind is ArtifactKind.PREDICTION and self.model_id is None:
            raise GovernanceError("prediction model identity missing")
        if self.kind in (ArtifactKind.PREDICTION, ArtifactKind.BACKTEST) and self.run_id is None:
            raise GovernanceError("prediction/backtest identity missing")


def input_references(
    nodes: Iterable[ResearchArtifactLineage],
) -> tuple[tuple[str, str, str | None], ...]:
    """Bind each ordered input to its artifact, content and exact source revision."""
    return tuple((node.artifact_id, node.content_hash, node.snapshot_id) for node in nodes)


@dataclass(frozen=True, slots=True)
class DataLineage:
    nodes: tuple[ResearchArtifactLineage, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.nodes, tuple) or not 1 <= len(self.nodes) <= 20000:
            raise GovernanceError("lineage requires 1..20000 nodes")
        seen: dict[str, ResearchArtifactLineage] = {}
        allowed = {
            ArtifactKind.FEATURES: {ArtifactKind.RAW},
            ArtifactKind.DATASET: {ArtifactKind.FEATURES},
            ArtifactKind.FOLD: {ArtifactKind.DATASET},
            ArtifactKind.MODEL: {ArtifactKind.FOLD},
            ArtifactKind.PREDICTION: {ArtifactKind.MODEL, ArtifactKind.DATASET},
            ArtifactKind.BACKTEST: {ArtifactKind.RAW, ArtifactKind.PREDICTION},
        }
        for node in self.nodes:
            if not isinstance(node, ResearchArtifactLineage):
                raise GovernanceError("invalid lineage node")
            node.__post_init__()
            if node.artifact_id in seen:
                raise GovernanceError("duplicate lineage artifact")
            if any(parent not in seen for parent in node.parents):
                raise GovernanceError("missing, unordered or cyclic lineage parent")
            if any(aware(seen[p].created_at) > aware(node.created_at) for p in node.parents):
                raise GovernanceError("lineage parent created after child")
            kinds = {seen[p].kind for p in node.parents}
            if node.kind is not ArtifactKind.RAW:
                if not kinds.issubset(allowed[node.kind]):
                    raise GovernanceError("lineage omitted a required transformation boundary")
                if node.kind is ArtifactKind.PREDICTION and (
                    kinds != allowed[node.kind] or len(node.parents) != 2
                ):
                    raise GovernanceError("prediction requires exactly one model and one dataset")
                for parent_id in node.parents:
                    parent = seen[parent_id]
                    if node.kind is ArtifactKind.DATASET and (
                        parent.feature_schema != node.feature_schema
                        or parent.content_hash
                        != content_hash(
                            (
                                input_references(seen[p] for p in parent.parents),
                                parent.feature_schema,
                                node.dataset_hash,
                            )
                        )
                    ):
                        raise GovernanceError("dataset feature inputs or schema mismatch")
                    if node.kind is ArtifactKind.FOLD and node.dataset_hash != parent.dataset_hash:
                        raise GovernanceError("fold dataset identity mismatch")
                    if (
                        node.kind is ArtifactKind.MODEL
                        and node.training_hash != parent.training_hash
                    ):
                        raise GovernanceError("model training identity mismatch")
                    if node.kind is ArtifactKind.MODEL and node.fit_cutoff != parent.fit_cutoff:
                        raise GovernanceError("model fit cutoff mismatch")
                    if (
                        node.kind is ArtifactKind.PREDICTION
                        and parent.kind is ArtifactKind.MODEL
                        and node.model_id != parent.model_id
                    ):
                        raise GovernanceError("prediction model identity mismatch")
                    if (
                        node.kind is ArtifactKind.PREDICTION
                        and parent.kind is ArtifactKind.DATASET
                        and node.dataset_hash != parent.dataset_hash
                    ):
                        raise GovernanceError("prediction input dataset identity mismatch")
            if node.kind is ArtifactKind.DATASET and node.content_hash != node.dataset_hash:
                raise GovernanceError("dataset content identity mismatch")
            if node.kind is ArtifactKind.FOLD and node.content_hash != node.training_hash:
                raise GovernanceError("fold content identity mismatch")
            if node.kind is ArtifactKind.MODEL and node.content_hash != node.model_id:
                raise GovernanceError("model content identity mismatch")
            if node.kind is ArtifactKind.BACKTEST and node.content_hash != content_hash(
                (node.run_id, input_references(seen[p] for p in node.parents))
            ):
                raise GovernanceError("backtest source manifest differs from the recorded run")
            seen[node.artifact_id] = node

    @property
    def lineage_hash(self) -> str:
        return content_hash(self)

    def ancestors(self, artifact_id: str) -> tuple[ResearchArtifactLineage, ...]:
        """Return stable topological ancestry, including the requested artifact."""
        self.__post_init__()
        by_id = {n.artifact_id: n for n in self.nodes}
        if artifact_id not in by_id:
            raise GovernanceError("unknown lineage artifact")
        wanted = {artifact_id}
        pending = [artifact_id]
        while pending:
            for parent in by_id[pending.pop()].parents:
                if parent not in wanted:
                    wanted.add(parent)
                    pending.append(parent)
        return tuple(n for n in self.nodes if n.artifact_id in wanted)

    def affected(self, asset_id: str) -> tuple[str, ...]:
        """Trace raw and downstream identities for review/deletion preview, without I/O."""
        self.__post_init__()
        affected: set[str] = set()
        for node in self.nodes:
            if node.asset_id == asset_id or affected.intersection(node.parents):
                affected.add(node.artifact_id)
        if not affected:
            raise GovernanceError("asset absent from lineage")
        return tuple(n.artifact_id for n in self.nodes if n.artifact_id in affected)


def audit_lineage(
    lineage: DataLineage,
    context: GovernanceContext,
    artifact_id: str,
    intended_use: IntendedUse,
    as_of: datetime,
) -> Decision:
    """Recheck all actually used roots; technical transformations do not erase restrictions."""
    nodes = lineage.ancestors(artifact_id)
    checks = []
    trained = {n.artifact_id for n in nodes if n.kind is ArtifactKind.MODEL}
    for ancestor in reversed(nodes):
        if ancestor.artifact_id in trained:
            trained.update(ancestor.parents)
    for node in nodes:
        if aware(node.created_at) > aware(as_of):
            raise GovernanceError("artifact did not exist at operation time")
        if node.kind is not ArtifactKind.RAW:
            continue
        assert node.asset_id is not None
        asset = context.asset(node.asset_id)
        if node.snapshot_id != asset.snapshot_id or node.content_hash != asset.content_hash:
            raise GovernanceError("raw lineage differs from registered asset")
        if aware(node.created_at) < aware(asset.acquired_at):
            raise GovernanceError("raw lineage predates actual receipt")
        snapshot = next((s for s in context.snapshots if s.snapshot_id == asset.snapshot_id), None)
        if snapshot is None or aware(node.created_at) < aware(snapshot.evidence.recorded_at):
            raise GovernanceError("raw lineage predates provenance recording")
        used_for_training = node.artifact_id in trained
        uses = {IntendedUse.TRAIN, IntendedUse.DERIVED} if used_for_training else {intended_use}
        for use in sorted(uses):
            checks.append(evaluate_data_access(context, asset, use, as_of))
        if used_for_training:
            checks.append(
                evaluate_source_access(context.registry, asset, intended_use, as_of, derived=True)
            )
    return combine_decisions(*checks)
