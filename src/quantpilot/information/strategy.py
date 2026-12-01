"""Synthetic event signal through the existing M6 risk/execution/ledger path."""

from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal, localcontext

from quantpilot.backtest.contracts import Intent, Side, number
from quantpilot.backtest.engine import BacktestResult, audit_result, run_backtest
from quantpilot.backtest.execution import value_ledger
from quantpilot.backtest.strategies import DecisionContext
from quantpilot.indicators.precision import indicator_context
from quantpilot.information.aggregate import aggregate_information
from quantpilot.information.clock import SyntheticInformationClock
from quantpilot.information.contracts import InformationError
from quantpilot.information.store import InformationStore, information_as_of
from quantpilot.research.contracts import ResearchSource, canonical_json, content_hash


@dataclass(frozen=True, slots=True)
class InformationStrategy:
    store: InformationStore
    clock: SyntheticInformationClock = SyntheticInformationClock()
    window_seconds: int = 86400
    target_weight: Decimal = Decimal("0.25")
    threshold: Decimal = Decimal("0.25")
    version: str = "synthetic-information-strategy-v1"

    def __post_init__(self) -> None:
        if not isinstance(self.store, InformationStore):
            raise InformationError("strategy requires information store")
        self.store.__post_init__()
        if not isinstance(self.clock, SyntheticInformationClock):
            raise InformationError("strategy requires explicit synthetic clock")
        self.clock.__post_init__()
        if type(self.window_seconds) is not int or not 1 <= self.window_seconds <= 366 * 86400:
            raise InformationError("strategy window outside supported bounds")
        number(self.target_weight, "target_weight", Decimal(0), Decimal(1))
        number(self.threshold, "threshold", Decimal(0), Decimal(1))
        if self.version != "synthetic-information-strategy-v1":
            raise InformationError("unsupported information strategy")

    @property
    def identity(self) -> object:
        return {
            "version": self.version,
            "source_log_hash": self.store.log_hash,
            "clock": self.clock,
            "window_seconds": self.window_seconds,
            "target_weight": self.target_weight,
            "threshold": self.threshold,
        }

    def decide(self, context: DecisionContext) -> Intent | None:
        self.__post_init__()
        at = self.clock.at(context.at)
        if not context.history:
            raise InformationError("decision requires known price history")
        bar = context.history[-1]
        features = aggregate_information(
            information_as_of(self.store, at),
            str(bar.symbol),
            timedelta(seconds=self.window_seconds),
        )
        score = features.net_score
        if score is None or features.conflict_count:
            return None
        if score > self.threshold:
            target = self.target_weight
        elif score < self.threshold.copy_negate():
            target = Decimal(0)
        else:
            return None
        with localcontext(indicator_context()):
            equity = value_ledger(context.ledger, context.marks, context.at).equity
            desired = int(equity * target / bar.close / context.lot_size) * context.lot_size
        delta = desired - context.ledger.quantity(str(bar.symbol))
        if not delta:
            return None
        return Intent(
            Side.BUY if delta > 0 else Side.SELL,
            abs(delta),
            f"information:{content_hash(features)}",
        )


def audit_information_backtest(
    result: BacktestResult, sources: tuple[ResearchSource, ...], strategy: InformationStrategy
) -> None:
    """Bind M6 accounting audit to a complete causal replay from the supplied receipt log.

    An internally consistent ledger alone does not establish that a signal used
    available text. This extra audit compares every intent, order and event to
    the frozen built-in information strategy. It does not authenticate source claims.
    """
    if not isinstance(result, BacktestResult) or type(strategy) is not InformationStrategy:
        raise InformationError("information backtest audit requires result and built-in strategy")
    audit_result(result)
    strategy.__post_init__()
    expected = run_backtest(sources, strategy, result.config)
    if canonical_json(result) != canonical_json(expected):
        raise InformationError("backtest differs from causal information replay")
