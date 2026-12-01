"""Strict v1 event payload decoding and reconstruction from observations and decisions.

This validates internal evidence consistency, not external source authenticity or authorization.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass, fields, is_dataclass
from datetime import date
from decimal import Decimal, DecimalException
from enum import Enum, IntEnum
from types import UnionType
from typing import TYPE_CHECKING, TypeVar, cast, get_args, get_origin, get_type_hints

from quantpilot.backtest.contracts import (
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
    integer,
    transition,
)
from quantpilot.backtest.execution import apply_fill, attempt_fill, submission_reason, value_ledger
from quantpilot.backtest.predictions import Prediction
from quantpilot.data.contracts import OHLCVBar
from quantpilot.errors import DataValidationError
from quantpilot.research.contracts import (
    FeatureSpec,
    ModelConfig,
    ModelKind,
    canonical_json,
    content_hash,
)
from quantpilot.research.models import PreprocessingState, lightgbm_parameters

if TYPE_CHECKING:
    from quantpilot.backtest.engine import BacktestResult

T = TypeVar("T")


def _pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise BacktestError("duplicate JSON key")
        result[key] = value
    return result


def _constant(value: str) -> object:
    raise BacktestError(f"nonfinite JSON constant: {value}")


def _decode(value: object, schema: object) -> object:
    """Exact JSON types, fixed dataclass keys; no coercion of bools, floats or numeric strings."""
    origin, args = get_origin(schema), get_args(schema)
    if origin is UnionType:
        for member in args:
            try:
                return _decode(value, member)
            except (BacktestError, DataValidationError, ValueError, TypeError):
                continue
        raise BacktestError("payload union type mismatch")
    if schema is type(None):
        if value is not None:
            raise BacktestError("expected null")
        return None
    if schema in (str, int, bool, float):
        if type(value) is not schema:
            raise BacktestError("payload scalar type mismatch")
        return value
    if schema is Decimal:
        if not isinstance(value, str):
            raise BacktestError("Decimal payload must be text")
        parsed = Decimal(value)
        if not parsed.is_finite():
            raise BacktestError("nonfinite Decimal payload")
        return parsed
    if schema is date:
        if not isinstance(value, str):
            raise BacktestError("date payload must be ISO text")
        parsed_date = date.fromisoformat(value)
        if parsed_date.isoformat() != value:
            raise BacktestError("noncanonical date")
        return parsed_date
    if isinstance(schema, type) and issubclass(schema, Enum):
        scalar = int if issubclass(schema, IntEnum) else str
        if type(value) is not scalar:
            raise BacktestError("enum payload type mismatch")
        return schema(value)
    if origin is tuple:
        if not isinstance(value, list) or len(args) != 2 or args[1] is not Ellipsis:
            raise BacktestError("expected homogeneous JSON array")
        return tuple(_decode(v, args[0]) for v in value)
    if origin is dict:
        if not isinstance(value, dict):
            raise BacktestError("expected JSON object")
        return {_decode(k, args[0]): _decode(v, args[1]) for k, v in value.items()}
    if isinstance(schema, type) and is_dataclass(schema):
        if not isinstance(value, dict) or set(value) != {f.name for f in fields(schema)}:
            raise BacktestError("payload fields do not match frozen schema")
        hints = get_type_hints(schema)
        constructor = cast(Callable[..., object], schema)
        return constructor(**{k: _decode(v, hints[k]) for k, v in value.items()})
    raise BacktestError("unsupported payload schema")


def decode_payload(raw: str, schema: type[T]) -> T:
    """Reject duplicate keys, nonfinite numbers, unknown fields and noncanonical serialization."""
    try:
        if type(raw) is not str:
            raise BacktestError("payload must be canonical JSON text")
        data: object = json.loads(raw, object_pairs_hook=_pairs, parse_constant=_constant)
        decoded = _decode(data, schema)
        if canonical_json(decoded) != raw:
            raise BacktestError("noncanonical event payload")
        return cast(T, decoded)
    except (ValueError, TypeError, DecimalException, DataValidationError) as exc:
        raise BacktestError(f"invalid {schema.__name__} event payload: {exc}") from exc


@dataclass(frozen=True, slots=True)
class OpenFact:
    quote: Mark
    capacity: int
    tradable: bool


@dataclass(frozen=True, slots=True)
class DecisionFact:
    symbol: str
    intent: Intent | None
    known_prefix_hash: str
    ledger_hash: str


@dataclass(frozen=True, slots=True)
class FitFact:
    config: ModelConfig
    feature_spec: FeatureSpec
    training_hash: str
    model_hash: str
    preprocessing: PreprocessingState
    software_versions: dict[str, str]
    model_version: str
    native_parameters: dict[str, str | int | float | bool] | None


@dataclass(frozen=True, slots=True)
class TrainingFact:
    fold_id: str
    fit_cutoff: date
    trained_at: EventTime
    max_training_label_available: date
    model_hash: str
    training_hash: str
    fit: FitFact


_SCHEMAS: dict[str, type[object]] = {
    "open": OpenFact,
    "close": OHLCVBar,
    "training": TrainingFact,
    "prediction": Prediction,
    "decision": DecisionFact,
    "order": Order,
    "fill": Fill,
    "valuation": Valuation,
}


def audit_events(result: "BacktestResult") -> None:
    """Reconstruct the whole legal log and reconcile it with every authoritative result fact."""
    result.config.__post_init__()
    if not result.events or not result.curve:
        raise BacktestError("empty event log or curve")
    if content_hash(result.events) != result.event_hash:
        raise BacktestError("event digest does not match recorded result")
    opens: dict[tuple[date, str], OpenFact] = {}
    closes: dict[tuple[date, str], OHLCVBar] = {}
    decisions: dict[tuple[date, str], DecisionFact] = {}
    predictions: dict[tuple[date, str], Prediction] = {}
    training: dict[str, TrainingFact] = {}
    for index, event in enumerate(result.events):
        integer(event.sequence, "event sequence")
        event.at.__post_init__()
        if event.sequence != index + 1 or (index and event.at < result.events[index - 1].at):
            raise BacktestError("nonmonotonic event sequence")
        if type(event.kind) is not str or event.kind not in _SCHEMAS:
            raise BacktestError("unknown event kind")
        fact = decode_payload(event.payload_json, _SCHEMAS[event.kind])
        if isinstance(fact, OpenFact):
            key = (event.at.day, fact.quote.symbol)
            integer(fact.capacity, "capacity", 0)
            if key in opens or fact.quote.at != event.at or event.at.phase is not Phase.OPEN:
                raise BacktestError("duplicate or mistimed open")
            opens[key] = fact
        elif isinstance(fact, OHLCVBar):
            key = (fact.trade_date, str(fact.symbol))
            if key in closes or event.at != EventTime(fact.trade_date, Phase.CLOSE):
                raise BacktestError("duplicate or mistimed close")
            closes[key] = fact
        elif isinstance(fact, DecisionFact):
            key = (event.at.day, fact.symbol)
            if key in decisions or event.at.phase is not Phase.DECIDE:
                raise BacktestError("duplicate or mistimed decision")
            decisions[key] = fact
        elif isinstance(fact, Prediction):
            key = (event.at.day, fact.symbol)
            fact.validate_for(fact.symbol, EventTime(event.at.day, Phase.DECIDE))
            if key in predictions or event.at != fact.available_at:
                raise BacktestError("duplicate or mistimed prediction")
            predictions[key] = fact
        elif isinstance(fact, TrainingFact):
            if (
                fact.fold_id in training
                or event.at != fact.trained_at
                or event.at.phase is not Phase.TRAIN
                or not fact.max_training_label_available < fact.fit_cutoff <= event.at.day
                or fact.fit.training_hash != fact.training_hash
                or fact.fit.model_hash != fact.model_hash
                or fact.fit.software_versions.get("model") != fact.fit.model_version
            ):
                raise BacktestError("invalid training identity or time")
            native = (
                lightgbm_parameters(fact.fit.config)
                if fact.fit.config.kind is ModelKind.LIGHTGBM
                else None
            )
            if canonical_json(native) != canonical_json(fact.fit.native_parameters):
                raise BacktestError("native model parameter mismatch")
            training[fact.fold_id] = fact
    research_events = tuple(e for e in result.events if e.kind in ("training", "prediction"))
    if research_events != result.research_events:
        raise BacktestError("research event facts differ from event log")
    if bool(research_events) != (result.research_run_id is not None):
        raise BacktestError("research provenance mismatch")
    if not closes or set(opens) != set(closes) or set(decisions) != set(closes):
        raise BacktestError("open/close/decision coverage mismatch")
    if not set(predictions).issubset(closes):
        raise BacktestError("prediction has no observation")
    dates = sorted({key[0] for key in closes})
    symbols = sorted({key[1] for key in closes})
    config = result.config
    overrides = {(c.day, c.symbol): c for c in config.capacities}
    if not set(overrides).issubset(closes) or any(c.day not in dates for c in config.cancellations):
        raise BacktestError("schedule references nonexistent observation")
    expected: list[tuple[EventTime, str, str]] = []
    orders: dict[int, Order] = {}
    fills: list[Fill] = []
    curve: list[Valuation] = []
    ledger = Ledger(config.initial_cash, config.initial_cash)
    marks: dict[str, Mark] = {}
    history: dict[str, list[OHLCVBar]] = {s: [] for s in symbols}

    def emit(at: EventTime, kind: str, fact: object) -> None:
        expected.append((at, kind, canonical_json(fact)))

    def save(order: Order) -> None:
        orders[order.order_id] = order
        emit(order.updated_at, "order", order)

    for day in dates:
        for fact in training.values():
            if fact.trained_at.day == day:
                emit(fact.trained_at, "training", fact)
        for cancel in config.cancellations:
            if cancel.day == day:
                old = orders.get(cancel.order_id)
                if old is None or old.status is not Status.ACCEPTED:
                    raise BacktestError("cancellation lacks pending order")
                save(
                    transition(
                        old, Status.CANCELLED, EventTime(day, Phase.OPEN), "scheduled_cancel"
                    )
                )
        today = tuple(s for s in symbols if (day, s) in closes)
        for symbol in today:
            opening = opens[(day, symbol)]
            override = overrides.get((day, symbol))
            capacity = override.quantity if override else config.default_capacity
            tradable = override.tradable if override else True
            mark = Mark(symbol, closes[(day, symbol)].open, EventTime(day, Phase.OPEN))
            if canonical_json(opening) != canonical_json(OpenFact(mark, capacity, tradable)):
                raise BacktestError("open quote/capacity differs from observation/config")
            marks[symbol] = mark
            emit(mark.at, "open", opening)
        for old in tuple(orders.values()):
            if old.status is not Status.ACCEPTED or old.symbol not in today:
                continue
            opening = opens[(day, old.symbol)]
            at = EventTime(day, Phase.FILL)
            fill, reason = attempt_fill(
                old,
                at,
                opening.quote.price,
                opening.capacity,
                opening.tradable,
                config,
                ledger,
                tuple(marks.values()),
                len(fills) + 1,
            )
            if fill is None:
                status = Status.EXPIRED if reason == "no_synthetic_liquidity" else Status.REJECTED
                save(transition(old, status, at, reason))
            else:
                ledger = apply_fill(ledger, fill)
                fills.append(fill)
                emit(at, "fill", fill)
                status = Status.FILLED if fill.quantity == old.quantity else Status.PARTIALLY_FILLED
                updated = transition(old, status, at, reason, fill.quantity)
                save(updated)
                if status is Status.PARTIALLY_FILLED:
                    save(
                        transition(
                            updated, Status.EXPIRED, at, "single_attempt_remainder", fill.quantity
                        )
                    )
        for symbol in today:
            bar = closes[(day, symbol)]
            history[symbol].append(bar)
            marks[symbol] = Mark(symbol, bar.close, EventTime(day, Phase.CLOSE))
            emit(EventTime(day, Phase.CLOSE), "close", bar)
        for symbol in today:
            prediction = predictions.get((day, symbol))
            if prediction is None:
                continue
            trained = training.get(prediction.fold_id)
            if (
                trained is None
                or prediction.trained_at != trained.trained_at
                or prediction.fit_cutoff != trained.fit_cutoff
                or prediction.max_training_label_available != trained.max_training_label_available
                or prediction.training_hash != trained.training_hash
                or prediction.model_hash != trained.model_hash
                or prediction.config_hash != content_hash(trained.fit.config)
                or prediction.feature_spec_hash != content_hash(trained.fit.feature_spec)
                or prediction.known_prefix_hash != content_hash(tuple(history[symbol]))
            ):
                raise BacktestError("prediction source/model/time binding mismatch")
            emit(prediction.available_at, "prediction", prediction)
        for symbol in today:
            decision = decisions[(day, symbol)]
            if decision.known_prefix_hash != content_hash(
                tuple(history[symbol])
            ) or decision.ledger_hash != content_hash(ledger):
                raise BacktestError("decision prefix/ledger evidence mismatch")
            emit(EventTime(day, Phase.DECIDE), "decision", decision)
        for symbol in today:
            intent = decisions[(day, symbol)].intent
            if intent is None:
                continue
            at = EventTime(day, Phase.SUBMIT)
            old = Order(
                len(orders) + 1,
                symbol,
                intent.side,
                intent.quantity,
                EventTime(day, Phase.DECIDE),
                at,
                reason=intent.reason,
            )
            save(old)
            old = transition(old, Status.SUBMITTED, at, intent.reason)
            save(old)
            rejection = submission_reason(old, tuple(marks.values()), config, ledger)
            save(
                transition(
                    old,
                    Status.REJECTED if rejection else Status.ACCEPTED,
                    at,
                    rejection or "queued_next_observation",
                )
            )
        valuation = value_ledger(ledger, tuple(marks.values()), EventTime(day, Phase.MARK))
        curve.append(valuation)
        emit(valuation.at, "valuation", valuation)
    for old in tuple(orders.values()):
        if old.status is Status.ACCEPTED:
            save(transition(old, Status.EXPIRED, EventTime(dates[-1], Phase.FINAL), "end_of_input"))
    actual = tuple((e.at, e.kind, e.payload_json) for e in result.events)
    if tuple(expected) != actual:
        raise BacktestError("event log differs from reconstructed state transitions")
    for actual_fact, expected_fact, name in (
        (result.orders, tuple(orders.values()), "orders"),
        (result.fills, tuple(fills), "fills"),
        (result.curve, tuple(curve), "curve"),
        (result.ledger, ledger, "ledger"),
    ):
        if canonical_json(actual_fact) != canonical_json(expected_fact):
            raise BacktestError(f"{name} differs from event replay")
