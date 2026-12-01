"""Immutable built-in strategy configurations and a prefix-only decision interface."""

from dataclasses import dataclass
from decimal import Decimal, localcontext
from typing import Protocol

from quantpilot.backtest.contracts import (
    BacktestError,
    EventTime,
    Intent,
    Ledger,
    Mark,
    RiskSpec,
    Side,
    number,
)
from quantpilot.backtest.execution import value_ledger
from quantpilot.backtest.predictions import Prediction
from quantpilot.data.contracts import OHLCVBar
from quantpilot.indicators.precision import indicator_context


@dataclass(frozen=True, slots=True)
class DecisionContext:
    at: EventTime
    history: tuple[OHLCVBar, ...]
    ledger: Ledger
    marks: tuple[Mark, ...]
    prediction: Prediction | None
    risk: RiskSpec
    lot_size: int


class Strategy(Protocol):
    @property
    def identity(self) -> object:
        """All parameters affecting decisions, serialized into the result identity."""
        ...

    def decide(self, context: DecisionContext) -> Intent | None:
        """Return an intent without ledger mutation or access to future observations."""
        ...


@dataclass(frozen=True, slots=True)
class BuiltinStrategy:
    kind: str = "zero"
    target_weight: Decimal = Decimal("0.25")
    threshold: Decimal = Decimal("0.005")
    version: str = "synthetic-strategy-v1"

    def __post_init__(self) -> None:
        if (
            self.kind not in ("zero", "hold", "prediction")
            or self.version != "synthetic-strategy-v1"
        ):
            raise BacktestError("unsupported strategy")
        number(self.target_weight, "target_weight", Decimal(0), Decimal(1))
        number(self.threshold, "threshold", Decimal(0), Decimal(1))

    @property
    def identity(self) -> object:
        return self

    def decide(self, context: DecisionContext) -> Intent | None:
        self.__post_init__()
        if self.kind == "zero" or (self.kind == "hold" and len(context.history) != 1):
            return None
        bar = context.history[-1]
        target = self.target_weight
        if self.kind == "prediction":
            prediction = context.prediction
            if prediction is None:
                return None
            prediction.validate_for(str(bar.symbol), context.at)
            if prediction.value < self.threshold.copy_negate():
                target = Decimal(0)
            elif prediction.value <= self.threshold:
                return None
        with localcontext(indicator_context()):
            equity = value_ledger(context.ledger, context.marks, context.at).equity
            desired = int(equity * target / bar.close / context.lot_size) * context.lot_size
        delta = desired - context.ledger.quantity(str(bar.symbol))
        if not delta:
            return None
        return Intent(Side.BUY if delta > 0 else Side.SELL, abs(delta), f"{self.kind}_target")
