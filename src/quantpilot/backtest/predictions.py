"""A sealed engine-owned, per-fold simulated as-of M5 forecast replay."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from quantpilot.backtest.contracts import BacktestError, EventTime, Phase
from quantpilot.data.contracts import DateRange
from quantpilot.research.contracts import (
    ModelConfig,
    ModelKind,
    ResearchDataset,
    ResearchSource,
    SplitPlan,
    canonical_json,
    content_hash,
)
from quantpilot.research.dataset import audit_dataset
from quantpilot.research.models import FittedModel, fit_model
from quantpilot.research.runner import ResearchRunSummary
from quantpilot.research.splits import build_fold
from quantpilot.research.verification import verify_run


@dataclass(frozen=True, slots=True)
class PredictionSpec:
    dataset: ResearchDataset
    plan: SplitPlan
    configs: tuple[ModelConfig, ...]
    summary: ResearchRunSummary
    selected: ModelKind = ModelKind.MEAN


@dataclass(frozen=True, slots=True)
class Prediction:
    symbol: str
    feature_at: EventTime
    generated_at: EventTime
    available_at: EventTime
    trained_at: EventTime
    fit_cutoff: date
    max_training_label_available: date
    value: Decimal
    fold_id: str
    model_hash: str
    training_hash: str
    config_hash: str
    feature_spec_hash: str
    known_prefix_hash: str

    def validate_for(self, symbol: str, decision_at: EventTime) -> None:
        """A timestamp check supplements (never replaces) engine-owned source replay."""
        if (
            self.symbol != symbol
            or self.feature_at.day != decision_at.day
            or self.feature_at.phase is not Phase.CLOSE
            or self.generated_at != EventTime(self.feature_at.day, Phase.PREDICT)
            or self.available_at != self.generated_at
            or self.available_at > decision_at
            or self.trained_at.phase is not Phase.TRAIN
            or self.trained_at > self.feature_at
            or not self.max_training_label_available < self.fit_cutoff <= self.trained_at.day
            or not self.value.is_finite()
        ):
            raise BacktestError("prediction identity or availability mismatch")


class ResearchReplay:
    """Created fresh inside each simulation, never accepted as an external mutable feed."""

    def __init__(self, sources: tuple[ResearchSource, ...], spec: PredictionSpec) -> None:
        if not isinstance(spec, PredictionSpec):
            raise BacktestError("predictions require actual PredictionSpec, not arbitrary JSON")
        audit_dataset(spec.dataset)
        if canonical_json(sources) != canonical_json(spec.dataset.sources):
            raise BacktestError("prediction sources differ from execution sources")
        if not isinstance(spec.selected, ModelKind):
            raise BacktestError("selected model requires ModelKind")
        verify_run(spec.summary, spec.dataset, spec.plan, spec.configs)
        matches = tuple(c for c in spec.configs if c.kind is spec.selected)
        if len(matches) != 1:
            raise BacktestError("selected model is not bound to verified research config")
        self.spec = spec
        self.config = matches[0]
        self.samples = {s.key: s for s in spec.dataset.samples}
        self.windows: tuple[tuple[str, str, DateRange], ...] = tuple(
            (f"validation-{i + 1}", "validation", window)
            for i, window in enumerate(spec.plan.validation_ranges)
        ) + (("final-test", "test", spec.plan.test_range),)
        self.models: dict[str, tuple[FittedModel, date, EventTime]] = {}
        self.last_key: tuple[date, str] | None = None

    def start_day(self, day: date) -> tuple[dict[str, object], ...]:
        """Train at the first observed morning of each predeclared fold, before open quotes."""
        events: list[dict[str, object]] = []
        for fold_id, role, interval in self.windows:
            if not interval.start <= day <= interval.end or fold_id in self.models:
                continue
            fold = build_fold(
                self.spec.dataset,
                fold_id=fold_id,
                role=role,
                train_start=self.spec.plan.train_start,
                evaluation_range=interval,
            )
            latest = max(
                s.label_available_at
                for s in fold.training.samples
                if s.label_available_at is not None
            )
            model = fit_model(fold.training, self.config)
            trained_at = EventTime(day, Phase.TRAIN)
            self.models[fold_id] = (model, latest, trained_at)
            events.append(
                {
                    "fold_id": fold_id,
                    "fit_cutoff": interval.start,
                    "trained_at": trained_at,
                    "max_training_label_available": latest,
                    "model_hash": model.model_hash,
                    "training_hash": model.training_hash,
                    "fit": model.describe(),
                }
            )
        return tuple(events)

    def publish(self, symbol: str, day: date, known_prefix_hash: str) -> Prediction | None:
        """Fit only the current fold's strictly past labels; expose no actual future return."""
        key = (day, symbol)
        if self.last_key is not None and key <= self.last_key:
            raise BacktestError("prediction cursor must advance monotonically")
        self.last_key = key
        sample = self.samples.get(key)
        if sample is None:
            raise BacktestError("prediction observation missing from audited source")
        window = next((w for w in self.windows if w[2].start <= day <= w[2].end), None)
        if window is None or all(v is None for v in sample.feature_values):
            return None
        fold_id, _, interval = window
        if fold_id not in self.models:
            raise BacktestError("current fold must train before the open event")
        model, latest, trained_at = self.models[fold_id]
        predicted = model.predict((sample.feature_values,))[0]
        result = Prediction(
            symbol,
            EventTime(day, Phase.CLOSE),
            EventTime(day, Phase.PREDICT),
            EventTime(day, Phase.PREDICT),
            trained_at,
            interval.start,
            latest,
            predicted,
            fold_id,
            model.model_hash,
            model.training_hash,
            content_hash(self.config),
            content_hash(model.feature_spec),
            known_prefix_hash,
        )
        result.validate_for(symbol, EventTime(day, Phase.DECIDE))
        return result
