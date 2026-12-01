"""Frozen synthetic execution assumptions, event clocks, orders and ledger values."""

from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal, localcontext
from enum import IntEnum, StrEnum

from quantpilot.data.contracts import StockSymbol
from quantpilot.errors import DataValidationError
from quantpilot.indicators.precision import indicator_context

ZERO = Decimal("0")
CENT = Decimal("0.01")
TICK = Decimal("0.0001")
VERSION = "synthetic-next-open-v1"
BACKTEST_DISCLAIMER = "Synthetic Backtest Only — Not Real Trading Evidence"


class BacktestError(DataValidationError):
    """Invalid simulation input, impossible transition, or inconsistent accounting."""


def number(value: Decimal, name: str, low: Decimal = ZERO, high: Decimal = Decimal("1e24")) -> None:
    """Require a bounded finite Decimal without float coercion."""
    if not isinstance(value, Decimal) or not value.is_finite() or not low <= value <= high:
        raise BacktestError(f"{name} must be a finite Decimal in [{low}, {high}]")


def integer(value: int, name: str, low: int = 1, high: int = 10**9) -> None:
    """Reject booleans, fractional shares and unbounded counts."""
    if type(value) is not int or not low <= value <= high:
        raise BacktestError(f"{name} must be an integer in [{low}, {high}]")


def money(value: Decimal) -> Decimal:
    """Quantize monetary arithmetic independently of the caller's Decimal context."""
    with localcontext(indicator_context()):
        return value.quantize(CENT)


def cash_value(value: Decimal, name: str) -> None:
    number(value, name)
    if money(value) != value:
        raise BacktestError(f"{name} must have cent precision")


def symbol_value(symbol: str) -> None:
    if type(symbol) is not str:
        raise BacktestError("symbol must be canonical text")
    StockSymbol.parse(symbol)


class Phase(IntEnum):
    TRAIN = 0
    OPEN = 10
    FILL = 20
    CLOSE = 30
    PREDICT = 40
    DECIDE = 50
    SUBMIT = 60
    MARK = 70
    FINAL = 80


@dataclass(frozen=True, slots=True, order=True)
class EventTime:
    day: date
    phase: Phase

    def __post_init__(self) -> None:
        if type(self.day) is not date or not isinstance(self.phase, Phase):
            raise BacktestError("event time requires date and synthetic Phase")


class Side(StrEnum):
    BUY = "buy"
    SELL = "sell"


class Status(StrEnum):
    CREATED = "created"
    SUBMITTED = "submitted"
    ACCEPTED = "accepted"
    PARTIALLY_FILLED = "partially_filled"
    FILLED = "filled"
    REJECTED = "rejected"
    CANCELLED = "cancelled"
    EXPIRED = "expired"


@dataclass(frozen=True, slots=True)
class CostSpec:
    commission_rate: Decimal = Decimal("0.001")
    minimum_commission: Decimal = Decimal("1.00")
    fixed_fee: Decimal = ZERO
    buy_fee_rate: Decimal = ZERO
    sell_fee_rate: Decimal = Decimal("0.001")
    slippage_rate: Decimal = Decimal("0.001")
    version: str = "synthetic-cost-v1"

    def __post_init__(self) -> None:
        for name in ("commission_rate", "buy_fee_rate", "sell_fee_rate", "slippage_rate"):
            number(getattr(self, name), name, ZERO, Decimal("0.1"))
        for name in ("minimum_commission", "fixed_fee"):
            cash_value(getattr(self, name), name)
            number(getattr(self, name), name, ZERO, Decimal("1e9"))
        if self.version != "synthetic-cost-v1":
            raise BacktestError("unsupported cost version")


@dataclass(frozen=True, slots=True)
class RiskSpec:
    max_single_weight: Decimal = Decimal("0.6")
    max_gross_weight: Decimal = Decimal("0.9")
    minimum_cash: Decimal = ZERO
    max_order_notional: Decimal = Decimal("100000000")
    max_positions: int = 4

    def __post_init__(self) -> None:
        number(self.max_single_weight, "max_single_weight", ZERO, Decimal(1))
        number(self.max_gross_weight, "max_gross_weight", ZERO, Decimal(1))
        cash_value(self.minimum_cash, "minimum_cash")
        cash_value(self.max_order_notional, "max_order_notional")
        integer(self.max_positions, "max_positions", 1, 4)


@dataclass(frozen=True, slots=True)
class OpenCapacity:
    symbol: str
    day: date
    quantity: int
    tradable: bool = True

    def __post_init__(self) -> None:
        symbol_value(self.symbol)
        if type(self.day) is not date or type(self.tradable) is not bool:
            raise BacktestError("capacity requires date and boolean tradable")
        integer(self.quantity, "capacity", 0)


@dataclass(frozen=True, slots=True)
class CancelRequest:
    order_id: int
    day: date

    def __post_init__(self) -> None:
        integer(self.order_id, "order_id")
        if type(self.day) is not date:
            raise BacktestError("cancel requires date")


@dataclass(frozen=True, slots=True)
class BacktestConfig:
    initial_cash: Decimal = Decimal("100000.00")
    costs: CostSpec = CostSpec()
    risk: RiskSpec = RiskSpec()
    lot_size: int = 1
    default_capacity: int = 10**9
    capacities: tuple[OpenCapacity, ...] = ()
    cancellations: tuple[CancelRequest, ...] = ()
    version: str = VERSION

    def __post_init__(self) -> None:
        cash_value(self.initial_cash, "initial_cash")
        number(self.initial_cash, "initial_cash", CENT, Decimal("1e15"))
        if not isinstance(self.costs, CostSpec) or not isinstance(self.risk, RiskSpec):
            raise BacktestError("costs and risk require contract instances")
        self.costs.__post_init__()
        self.risk.__post_init__()
        integer(self.lot_size, "lot_size")
        integer(self.default_capacity, "default_capacity", 0)
        if not isinstance(self.capacities, tuple) or not isinstance(self.cancellations, tuple):
            raise BacktestError("schedules must be immutable tuples")
        for item in self.capacities:
            if not isinstance(item, OpenCapacity):
                raise BacktestError("invalid capacity item")
            item.__post_init__()
        for cancel in self.cancellations:
            if not isinstance(cancel, CancelRequest):
                raise BacktestError("invalid cancellation")
            cancel.__post_init__()
        if len({(x.symbol, x.day) for x in self.capacities}) != len(self.capacities):
            raise BacktestError("duplicate capacity date/symbol")
        if len({x.order_id for x in self.cancellations}) != len(self.cancellations):
            raise BacktestError("duplicate cancellation")
        if self.version != VERSION:
            raise BacktestError("unsupported execution version")


@dataclass(frozen=True, slots=True)
class Intent:
    side: Side
    quantity: int
    reason: str

    def __post_init__(self) -> None:
        if not isinstance(self.side, Side) or not isinstance(self.reason, str) or not self.reason:
            raise BacktestError("intent requires side and nonempty reason")
        integer(self.quantity, "quantity")


@dataclass(frozen=True, slots=True)
class Order:
    order_id: int
    symbol: str
    side: Side
    quantity: int
    decision_at: EventTime
    updated_at: EventTime
    status: Status = Status.CREATED
    filled_quantity: int = 0
    reason: str = "created"

    def __post_init__(self) -> None:
        integer(self.order_id, "order_id")
        symbol_value(self.symbol)
        integer(self.quantity, "quantity")
        integer(self.filled_quantity, "filled_quantity", 0, self.quantity)
        if not isinstance(self.side, Side) or not isinstance(self.status, Status):
            raise BacktestError("invalid side or status")
        if not isinstance(self.decision_at, EventTime) or not isinstance(
            self.updated_at, EventTime
        ):
            raise BacktestError("order times require EventTime")
        self.decision_at.__post_init__()
        self.updated_at.__post_init__()
        if self.decision_at.phase is not Phase.DECIDE or self.updated_at < self.decision_at:
            raise BacktestError("order cannot precede its decision")
        if self.status is Status.FILLED and self.filled_quantity != self.quantity:
            raise BacktestError("filled order quantity mismatch")
        if self.status is Status.PARTIALLY_FILLED and not 0 < self.filled_quantity < self.quantity:
            raise BacktestError("partial order quantity mismatch")
        if self.status not in (Status.FILLED, Status.PARTIALLY_FILLED, Status.EXPIRED):
            if self.filled_quantity:
                raise BacktestError("unfilled state carries fill quantity")
        if not isinstance(self.reason, str) or not self.reason:
            raise BacktestError("order requires audit reason")

    @property
    def remaining(self) -> int:
        return self.quantity - self.filled_quantity


_TRANSITIONS = {
    Status.CREATED: (Status.SUBMITTED,),
    Status.SUBMITTED: (Status.ACCEPTED, Status.REJECTED),
    Status.ACCEPTED: (
        Status.FILLED,
        Status.PARTIALLY_FILLED,
        Status.REJECTED,
        Status.CANCELLED,
        Status.EXPIRED,
    ),
    Status.PARTIALLY_FILLED: (Status.EXPIRED,),
}


def transition(
    order: Order, status: Status, at: EventTime, reason: str, filled_quantity: int = 0
) -> Order:
    """An immutable state machine; terminal orders cannot be revived."""
    order.__post_init__()
    if status not in _TRANSITIONS.get(order.status, ()) or at < order.updated_at:
        raise BacktestError("illegal order transition or reversed clock")
    if status in (Status.FILLED, Status.PARTIALLY_FILLED):
        if at.phase is not Phase.FILL or at.day <= order.decision_at.day:
            raise BacktestError("fill must follow decision date at FILL phase")
    elif filled_quantity != order.filled_quantity:
        raise BacktestError("non-fill transition changes quantity")
    return replace(
        order, status=status, updated_at=at, reason=reason, filled_quantity=filled_quantity
    )


@dataclass(frozen=True, slots=True)
class Fill:
    fill_id: int
    order_id: int
    symbol: str
    side: Side
    quantity: int
    at: EventTime
    reference_price: Decimal
    price: Decimal
    notional: Decimal
    commission: Decimal
    directional_fee: Decimal
    fixed_fee: Decimal
    slippage_cost: Decimal

    def __post_init__(self) -> None:
        integer(self.fill_id, "fill_id")
        integer(self.order_id, "order_id")
        symbol_value(self.symbol)
        integer(self.quantity, "quantity")
        if not isinstance(self.side, Side) or not isinstance(self.at, EventTime):
            raise BacktestError("invalid fill side/time")
        self.at.__post_init__()
        if self.at.phase is not Phase.FILL:
            raise BacktestError("fill requires FILL phase")
        for name in ("reference_price", "price"):
            number(getattr(self, name), name, TICK, Decimal("1.1e12"))
        for name in ("notional", "commission", "directional_fee", "fixed_fee", "slippage_cost"):
            cash_value(getattr(self, name), name)
        with localcontext(indicator_context()):
            if self.price % TICK != 0:
                raise BacktestError("fill price must lie on the 0.0001 tick grid")
            if self.notional <= 0 or money(self.price * self.quantity) != self.notional:
                raise BacktestError("invalid fill notional")
            adverse = self.price - self.reference_price
            if self.side is Side.SELL:
                adverse = -adverse
            if adverse < 0 or self.slippage_cost != money(adverse * self.quantity):
                raise BacktestError("invalid slippage cost or favorable slippage")

    @property
    def fees(self) -> Decimal:
        with localcontext(indicator_context()):
            return self.commission + self.directional_fee + self.fixed_fee


@dataclass(frozen=True, slots=True)
class Position:
    symbol: str
    quantity: int
    cost_basis: Decimal

    def __post_init__(self) -> None:
        symbol_value(self.symbol)
        integer(self.quantity, "position quantity")
        cash_value(self.cost_basis, "cost_basis")


@dataclass(frozen=True, slots=True)
class Ledger:
    initial_cash: Decimal
    cash: Decimal
    positions: tuple[Position, ...] = ()
    realized_pnl: Decimal = ZERO
    cumulative_fees: Decimal = ZERO
    fill_ids: tuple[int, ...] = ()
    order_ids: tuple[int, ...] = ()
    last_fill_at: EventTime | None = None

    def __post_init__(self) -> None:
        cash_value(self.initial_cash, "initial_cash")
        cash_value(self.cash, "cash")
        cash_value(self.cumulative_fees, "cumulative_fees")
        number(self.realized_pnl, "realized_pnl", Decimal("-1e24"))
        if money(self.realized_pnl) != self.realized_pnl:
            raise BacktestError("realized pnl must have cent precision")
        if not isinstance(self.positions, tuple):
            raise BacktestError("positions must be a tuple")
        for item in self.positions:
            if not isinstance(item, Position):
                raise BacktestError("invalid position")
            item.__post_init__()
        keys = tuple(p.symbol for p in self.positions)
        if keys != tuple(sorted(set(keys))):
            raise BacktestError("positions must be sorted and unique")
        if (
            not isinstance(self.fill_ids, tuple)
            or not isinstance(self.order_ids, tuple)
            or len(self.fill_ids) != len(self.order_ids)
        ):
            raise BacktestError("inconsistent applied fill/order identities")
        for ids in (self.fill_ids, self.order_ids):
            for value in ids:
                integer(value, "applied id")
            if len(set(ids)) != len(ids):
                raise BacktestError("duplicate applied event")
        if tuple(sorted(self.fill_ids)) != self.fill_ids:
            raise BacktestError("fill ids must increase")
        if bool(self.fill_ids) != (self.last_fill_at is not None):
            raise BacktestError("last fill clock mismatch")
        if self.last_fill_at is not None:
            self.last_fill_at.__post_init__()
            if self.last_fill_at.phase is not Phase.FILL:
                raise BacktestError("last fill requires FILL phase")
        with localcontext(indicator_context()):
            if self.cash + sum((p.cost_basis for p in self.positions), ZERO) != (
                self.initial_cash + self.realized_pnl
            ):
                raise BacktestError("cash/cost/realized ledger conservation failed")

    def quantity(self, symbol: str) -> int:
        return next((p.quantity for p in self.positions if p.symbol == symbol), 0)


@dataclass(frozen=True, slots=True)
class Mark:
    symbol: str
    price: Decimal
    at: EventTime

    def __post_init__(self) -> None:
        symbol_value(self.symbol)
        number(self.price, "mark", TICK, Decimal("1e12"))
        if not isinstance(self.at, EventTime) or self.at.phase not in (Phase.OPEN, Phase.CLOSE):
            raise BacktestError("mark requires a published open/close")
        self.at.__post_init__()


@dataclass(frozen=True, slots=True)
class Valuation:
    at: EventTime
    cash: Decimal
    market_value: Decimal
    equity: Decimal
    realized_pnl: Decimal
    unrealized_pnl: Decimal
    fees: Decimal
    exposure: Decimal | None
    marks: tuple[Mark, ...]
    stale_symbols: tuple[str, ...]
