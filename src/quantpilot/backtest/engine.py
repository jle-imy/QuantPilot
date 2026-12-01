"""Sequential open/fill/close/predict/decide/submit/mark simulation, entirely offline."""

import json
from dataclasses import dataclass
from decimal import Decimal, localcontext

from quantpilot.backtest.audit import audit_events
from quantpilot.backtest.contracts import (
    BACKTEST_DISCLAIMER,
    VERSION,
    BacktestConfig,
    BacktestError,
    EventTime,
    Fill,
    Intent,
    Ledger,
    Mark,
    Order,
    Phase,
    Status,
    Valuation,
    number,
    transition,
)
from quantpilot.backtest.execution import apply_fill, attempt_fill, submission_reason, value_ledger
from quantpilot.backtest.predictions import Prediction, PredictionSpec, ResearchReplay
from quantpilot.backtest.strategies import BuiltinStrategy, DecisionContext, Strategy
from quantpilot.data.contracts import OHLCVBar
from quantpilot.indicators.precision import indicator_context
from quantpilot.research.contracts import (
    DISCLAIMER,
    ResearchSource,
    canonical_json,
    content_hash,
    json_value,
)

_DEFAULT_STRATEGY = BuiltinStrategy()
_DEFAULT_CONFIG = BacktestConfig()


@dataclass(frozen=True, slots=True)
class AuditEvent:
    sequence: int
    at: EventTime
    kind: str
    payload_json: str


@dataclass(frozen=True, slots=True)
class BacktestResult:
    input_hash: str
    config: BacktestConfig
    strategy_json: str
    research_run_id: str | None
    events: tuple[AuditEvent, ...]
    orders: tuple[Order, ...]
    fills: tuple[Fill, ...]
    curve: tuple[Valuation, ...]
    ledger: Ledger
    event_hash: str = ""
    research_events: tuple[AuditEvent, ...] = ()

    @property
    def run_id(self) -> str:
        return content_hash(self)

    def as_dict(self) -> dict[str, object]:
        return {
            "schema": VERSION,
            "disclaimer": DISCLAIMER,
            "backtest_disclaimer": BACKTEST_DISCLAIMER,
            "is_synthetic": True,
            "cost_assumption": "Synthetic Cost Assumption",
            "run_id": self.run_id,
            "input_hash": self.input_hash,
            "audit_schema": "quantpilot.event-audit.v1",
            "event_hash": self.event_hash,
            "research_events": json_value(self.research_events),
            "config": json_value(self.config),
            "strategy": json.loads(self.strategy_json),
            "research_run_id": self.research_run_id,
            "events": [
                {
                    "sequence": e.sequence,
                    "at": json_value(e.at),
                    "kind": e.kind,
                    "payload": json.loads(e.payload_json),
                }
                for e in self.events
            ],
            "orders": json_value(self.orders),
            "fills": json_value(self.fills),
            "curve": json_value(self.curve),
            "ledger": json_value(self.ledger),
            "metrics": metrics(self),
            "limitations": [
                "synthetic logical availability only; no real-market evidence",
                "independent synthetic open capacity; no order book or daily-volume proxy",
                "no actual exchange rules, corporate actions, T+1, calendar or leverage",
                "single attempt, no cash reservation, no annualized statistics",
                "arbitrary caller Python strategies are not sandboxed",
            ],
        }


def metrics(result: BacktestResult) -> dict[str, object]:
    """Nonannualized risk and turnover with an explicit initial-cash drawdown anchor."""
    if not result.curve:
        raise BacktestError("empty equity curve")
    with localcontext(indicator_context()):
        initial = result.config.initial_cash
        peak = initial
        drawdown = Decimal(0)
        for point in result.curve:
            peak = max(peak, point.equity)
            drawdown = max(drawdown, (peak - point.equity) / peak)
        final = result.curve[-1]
        return {
            "initial_cash": str(initial),
            "final_equity": str(final.equity),
            "total_return": str(final.equity / initial - 1),
            "max_drawdown": str(drawdown),
            "realized_pnl": str(final.realized_pnl),
            "unrealized_pnl": str(final.unrealized_pnl),
            "cumulative_fees": str(final.fees),
            "fills": len(result.fills),
            "rejected_orders": sum(o.status is Status.REJECTED for o in result.orders),
            "unfilled_orders": sum(o.remaining > 0 for o in result.orders),
            "turnover": str(sum((f.notional for f in result.fills), Decimal(0)) / initial),
            "slippage_cost": str(sum((f.slippage_cost for f in result.fills), Decimal(0))),
            "final_exposure": str(final.exposure) if final.exposure is not None else None,
            "max_exposure": str(
                max(
                    (v.exposure for v in result.curve if v.exposure is not None), default=Decimal(0)
                )
            ),
            "annualized_return": None,
            "sharpe": None,
        }


def audit_result(result: BacktestResult) -> None:
    """Independently reconstruct balances and every saved mark from executed fills."""
    audit_events(result)
    state = Ledger(result.config.initial_cash, result.config.initial_cash)
    cursor = 0
    for point in result.curve:
        while cursor < len(result.fills) and result.fills[cursor].at <= point.at:
            state = apply_fill(state, result.fills[cursor])
            cursor += 1
        if value_ledger(state, point.marks, point.at) != point:
            raise BacktestError("equity curve differs from fill replay")
    if cursor != len(result.fills) or state != result.ledger:
        raise BacktestError("final ledger differs from fill replay")
    for index, event in enumerate(result.events):
        if event.sequence != index + 1 or (index and event.at < result.events[index - 1].at):
            raise BacktestError("nonmonotonic event sequence")
    fills = {f.order_id: f for f in result.fills}
    if len(fills) != len(result.fills):
        raise BacktestError("duplicate executed order")
    for order in result.orders:
        fill = fills.pop(order.order_id, None)
        if order.filled_quantity != (fill.quantity if fill else 0):
            raise BacktestError("order/fill quantity disagreement")
        if fill and (
            fill.symbol != order.symbol
            or fill.side is not order.side
            or fill.at.day <= order.decision_at.day
        ):
            raise BacktestError("order/fill identity or time disagreement")
    if fills:
        raise BacktestError("orphaned fill")


def run_backtest(
    sources: tuple[ResearchSource, ...],
    strategy: Strategy = _DEFAULT_STRATEGY,
    config: BacktestConfig = _DEFAULT_CONFIG,
    prediction_spec: PredictionSpec | None = None,
) -> BacktestResult:
    """Run a bounded synthetic simulation, never reading providers, caches, files or accounts."""
    if not isinstance(sources, tuple) or not 1 <= len(sources) <= 4:
        raise BacktestError("backtest requires 1..4 synthetic sources")
    if any(not isinstance(s, ResearchSource) for s in sources):
        raise BacktestError("source requires ResearchSource")
    checked = tuple(
        sorted(
            (ResearchSource(s.data, s.provenance) for s in sources),
            key=lambda s: str(s.data.request.symbol),
        )
    )
    symbols = tuple(str(s.data.request.symbol) for s in checked)
    if len(set(symbols)) != len(symbols):
        raise BacktestError("duplicate source symbol")
    if not isinstance(config, BacktestConfig):
        raise BacktestError("config requires BacktestConfig")
    config.__post_init__()
    for source in checked:
        for bar in source.data.bars:
            for name in ("open", "high", "low", "close"):
                number(getattr(bar, name), name, Decimal("0.0001"), Decimal("1e12"))
    identity = canonical_json(strategy.identity)
    if (
        isinstance(strategy, BuiltinStrategy)
        and strategy.kind == "prediction"
        and prediction_spec is None
    ):
        raise BacktestError("prediction strategy requires verified research")
    feed = ResearchReplay(checked, prediction_spec) if prediction_spec is not None else None
    bars = {(b.trade_date, str(b.symbol)): b for s in checked for b in s.data.bars}
    dates = sorted({key[0] for key in bars})
    capacities = {(c.day, c.symbol): c for c in config.capacities}
    if any(key not in bars for key in capacities):
        raise BacktestError("capacity references unknown observation")
    if any(c.day not in dates for c in config.cancellations):
        raise BacktestError("cancellation requires an observed engine date")
    events: list[AuditEvent] = []
    orders: dict[int, Order] = {}
    fills: list[Fill] = []
    curve: list[Valuation] = []
    history: dict[str, list[OHLCVBar]] = {symbol: [] for symbol in symbols}
    marks: dict[str, Mark] = {}
    ledger = Ledger(config.initial_cash, config.initial_cash)

    def emit(at: EventTime, kind: str, payload: object) -> None:
        if events and at < events[-1].at:
            raise BacktestError("engine clock reversed")
        events.append(AuditEvent(len(events) + 1, at, kind, canonical_json(payload)))

    def save(order: Order) -> None:
        orders[order.order_id] = order
        emit(order.updated_at, "order", order)

    for day in dates:
        if feed:
            for record in feed.start_day(day):
                emit(EventTime(day, Phase.TRAIN), "training", record)
        # Cancellations occur before publishing this date's open quotes, without price inspection.
        for cancel in config.cancellations:
            if cancel.day == day:
                order = orders.get(cancel.order_id)
                if order is None or order.status is not Status.ACCEPTED:
                    raise BacktestError("cancellation does not identify a pending order")
                save(
                    transition(
                        order, Status.CANCELLED, EventTime(day, Phase.OPEN), "scheduled_cancel"
                    )
                )
        today = tuple((symbol, bars[(day, symbol)]) for symbol in symbols if (day, symbol) in bars)
        for symbol, bar in today:
            mark = Mark(symbol, bar.open, EventTime(day, Phase.OPEN))
            marks[symbol] = mark
            cap = capacities.get((day, symbol))
            emit(
                mark.at,
                "open",
                {
                    "quote": mark,
                    "capacity": cap.quantity if cap else config.default_capacity,
                    "tradable": cap.tradable if cap else True,
                },
            )
        for order in tuple(orders.values()):
            if order.status is not Status.ACCEPTED or (day, order.symbol) not in bars:
                continue
            cap = capacities.get((day, order.symbol))
            at = EventTime(day, Phase.FILL)
            fill, reason = attempt_fill(
                order,
                at,
                marks[order.symbol].price,
                cap.quantity if cap else config.default_capacity,
                cap.tradable if cap else True,
                config,
                ledger,
                tuple(marks.values()),
                len(fills) + 1,
            )
            if fill is None:
                status = Status.EXPIRED if reason == "no_synthetic_liquidity" else Status.REJECTED
                save(transition(order, status, at, reason))
                continue
            ledger = apply_fill(ledger, fill)
            fills.append(fill)
            emit(at, "fill", fill)
            status = Status.FILLED if fill.quantity == order.quantity else Status.PARTIALLY_FILLED
            updated = transition(order, status, at, reason, fill.quantity)
            save(updated)
            if status is Status.PARTIALLY_FILLED:
                save(
                    transition(
                        updated, Status.EXPIRED, at, "single_attempt_remainder", fill.quantity
                    )
                )
        for symbol, bar in today:
            history[symbol].append(bar)
            marks[symbol] = Mark(symbol, bar.close, EventTime(day, Phase.CLOSE))
            emit(EventTime(day, Phase.CLOSE), "close", bar)
        predictions: dict[str, Prediction | None] = {}
        prefix_hashes = {symbol: content_hash(tuple(history[symbol])) for symbol, _ in today}
        for symbol, _ in today:
            predicted = feed.publish(symbol, day, prefix_hashes[symbol]) if feed else None
            predictions[symbol] = predicted
            if predicted:
                emit(predicted.available_at, "prediction", predicted)
        intents: list[tuple[str, Intent]] = []
        for symbol, _ in today:
            at = EventTime(day, Phase.DECIDE)
            context = DecisionContext(
                at,
                tuple(history[symbol]),
                ledger,
                tuple(marks.values()),
                predictions[symbol],
                config.risk,
                config.lot_size,
            )
            intent = strategy.decide(context)
            if intent is not None:
                if not isinstance(intent, Intent):
                    raise BacktestError("strategy must return Intent or None")
                intent.__post_init__()
                intents.append((symbol, intent))
            emit(
                at,
                "decision",
                {
                    "symbol": symbol,
                    "intent": intent,
                    "known_prefix_hash": prefix_hashes[symbol],
                    "ledger_hash": content_hash(ledger),
                },
            )
        for symbol, intent in intents:
            at = EventTime(day, Phase.SUBMIT)
            order = Order(
                len(orders) + 1,
                symbol,
                intent.side,
                intent.quantity,
                EventTime(day, Phase.DECIDE),
                at,
                reason=intent.reason,
            )
            save(order)
            order = transition(order, Status.SUBMITTED, at, intent.reason)
            save(order)
            rejection = submission_reason(order, tuple(marks.values()), config, ledger)
            save(
                transition(
                    order,
                    Status.REJECTED if rejection else Status.ACCEPTED,
                    at,
                    rejection or "queued_next_observation",
                )
            )
        at = EventTime(day, Phase.MARK)
        valuation = value_ledger(ledger, tuple(marks.values()), at)
        curve.append(valuation)
        emit(at, "valuation", valuation)
    for order in tuple(orders.values()):
        if order.status is Status.ACCEPTED:
            save(
                transition(order, Status.EXPIRED, EventTime(dates[-1], Phase.FINAL), "end_of_input")
            )
    if canonical_json(strategy.identity) != identity:
        raise BacktestError("strategy configuration changed during run")
    result = BacktestResult(
        content_hash(checked),
        config,
        identity,
        prediction_spec.summary.run_id if prediction_spec else None,
        tuple(events),
        tuple(orders.values()),
        tuple(fills),
        tuple(curve),
        ledger,
        content_hash(tuple(events)),
        tuple(e for e in events if e.kind in ("training", "prediction")),
    )
    audit_result(result)
    return result
