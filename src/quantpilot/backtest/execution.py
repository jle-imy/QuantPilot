"""Pure synthetic cost, accounting and pre/post-trade risk functions."""

from decimal import Decimal, localcontext

from quantpilot.backtest.contracts import (
    TICK,
    BacktestConfig,
    BacktestError,
    CostSpec,
    EventTime,
    Fill,
    Ledger,
    Mark,
    Order,
    Phase,
    Position,
    RiskSpec,
    Side,
    Status,
    Valuation,
    integer,
    money,
    number,
    symbol_value,
)
from quantpilot.indicators.precision import indicator_context


def price_fill(
    order: Order, at: EventTime, reference: Decimal, quantity: int, costs: CostSpec, fill_id: int
) -> Fill:
    """Price an accepted next-observation fill, with no ledger mutation."""
    order.__post_init__()
    costs.__post_init__()
    integer(quantity, "fill quantity", 1, order.remaining)
    number(reference, "open quote", TICK, Decimal("1e12"))
    if order.status is not Status.ACCEPTED or at.phase is not Phase.FILL:
        raise BacktestError("only accepted orders can fill at FILL phase")
    if at.day <= order.decision_at.day or at < order.updated_at:
        raise BacktestError("fill cannot precede submission or share decision date")
    terms = price_terms(reference, order.side, quantity, costs)
    return Fill(fill_id, order.order_id, order.symbol, order.side, quantity, at, reference, *terms)


def order_fees(notional: Decimal, side: Side, costs: CostSpec) -> tuple[Decimal, Decimal, Decimal]:
    """Round commission and the side-specific charge once per whole order."""
    with localcontext(indicator_context()):
        rate = costs.buy_fee_rate if side is Side.BUY else costs.sell_fee_rate
        return (
            money(max(costs.minimum_commission, notional * costs.commission_rate)),
            money(notional * rate),
            costs.fixed_fee,
        )


def price_terms(
    reference: Decimal, side: Side, quantity: int, costs: CostSpec
) -> tuple[Decimal, Decimal, Decimal, Decimal, Decimal, Decimal]:
    """Same tick/fee estimate for known-close submission and actual next-open execution."""
    number(reference, "reference quote", TICK, Decimal("1e12"))
    integer(quantity, "quantity")
    costs.__post_init__()
    if not isinstance(side, Side):
        raise BacktestError("quote requires Side")
    with localcontext(indicator_context()):
        direction = 1 if side is Side.BUY else -1
        raw = reference * (1 + direction * costs.slippage_rate)
        price = raw.quantize(TICK)
        # Tick rounding must not accidentally improve the raw quote, even at zero slippage.
        if direction * (price - reference) < 0:
            price += TICK * direction
        notional = money(price * quantity)
        if notional <= 0:
            raise BacktestError("invalid fill notional")
        return (
            price,
            notional,
            *order_fees(notional, side, costs),
            money(abs(price - reference) * quantity),
        )


def apply_fill(ledger: Ledger, fill: Fill) -> Ledger:
    """Atomic immutable accounting, including cent-rounded proportional cost allocation."""
    ledger.__post_init__()
    fill.__post_init__()
    if fill.fill_id in ledger.fill_ids or fill.order_id in ledger.order_ids:
        raise BacktestError("duplicate fill or repeat execution of order")
    if ledger.fill_ids and fill.fill_id <= ledger.fill_ids[-1]:
        raise BacktestError("fill sequence reversed")
    if ledger.last_fill_at is not None and fill.at < ledger.last_fill_at:
        raise BacktestError("fill clock reversed")
    positions = {p.symbol: p for p in ledger.positions}
    old = positions.get(fill.symbol)
    quantity = old.quantity if old else 0
    basis = old.cost_basis if old else Decimal(0)
    with localcontext(indicator_context()):
        realized = ledger.realized_pnl
        if fill.side is Side.BUY:
            cash = ledger.cash - fill.notional - fill.fees
            quantity += fill.quantity
            basis += fill.notional + fill.fees
        else:
            if fill.quantity > quantity:
                raise BacktestError("insufficient sellable quantity")
            allocated = (
                basis if fill.quantity == quantity else money(basis * fill.quantity / quantity)
            )
            cash = ledger.cash + fill.notional - fill.fees
            quantity -= fill.quantity
            basis -= allocated
            realized += fill.notional - fill.fees - allocated
        if cash < 0:
            raise BacktestError("insufficient cash including fees")
        if quantity:
            positions[fill.symbol] = Position(fill.symbol, quantity, basis)
        else:
            positions.pop(fill.symbol, None)
        return Ledger(
            ledger.initial_cash,
            cash,
            tuple(positions[key] for key in sorted(positions)),
            realized,
            ledger.cumulative_fees + fill.fees,
            ledger.fill_ids + (fill.fill_id,),
            ledger.order_ids + (fill.order_id,),
            fill.at,
        )


def value_ledger(ledger: Ledger, marks: tuple[Mark, ...], at: EventTime) -> Valuation:
    """Value only at known marks, preserving their clocks and enforcing conservation."""
    ledger.__post_init__()
    at.__post_init__()
    if ledger.last_fill_at is not None and at < ledger.last_fill_at:
        raise BacktestError("valuation precedes last fill time")
    if not isinstance(marks, tuple):
        raise BacktestError("marks must be a tuple")
    for mark in marks:
        mark.__post_init__()
        if mark.at > at:
            raise BacktestError("future mark")
    mapping = {m.symbol: m for m in marks}
    if len(mapping) != len(marks):
        raise BacktestError("duplicate mark")
    used: list[Mark] = []
    with localcontext(indicator_context()):
        market_value = Decimal("0.00")
        basis = Decimal("0.00")
        for position in ledger.positions:
            if position.symbol not in mapping:
                raise BacktestError("missing valuation price")
            mark = mapping[position.symbol]
            used.append(mark)
            market_value += money(position.quantity * mark.price)
            basis += position.cost_basis
        equity = ledger.cash + market_value
        unrealized = market_value - basis
        if equity != ledger.initial_cash + ledger.realized_pnl + unrealized:
            raise BacktestError("ledger conservation failed")
        return Valuation(
            at,
            ledger.cash,
            market_value,
            equity,
            ledger.realized_pnl,
            unrealized,
            ledger.cumulative_fees,
            market_value / equity if equity else None,
            tuple(used),
            tuple(m.symbol for m in used if m.at.day < at.day),
        )


def risk_reason(
    ledger: Ledger, proposed: Fill, marks: tuple[Mark, ...], risk: RiskSpec
) -> str | None:
    """Check tentative accounting; failed risk checks never mutate the original ledger."""
    proposed.__post_init__()
    return _quote_risk(
        ledger,
        proposed.symbol,
        proposed.side,
        proposed.quantity,
        proposed.notional,
        proposed.fees,
        marks,
        proposed.at,
        risk,
    )


def submission_reason(
    order: Order, marks: tuple[Mark, ...], config: BacktestConfig, ledger: Ledger
) -> str | None:
    """Estimate all limits at known close; do not reserve money or inspect next-open data."""
    order.__post_init__()
    config.__post_init__()
    if order.quantity % config.lot_size:
        return "lot_size"
    mark = next((m for m in marks if m.symbol == order.symbol), None)
    if mark is None or mark.at != EventTime(order.decision_at.day, Phase.CLOSE):
        raise BacktestError("submission requires this observation's known close")
    _, notional, commission, directional_fee, fixed, _ = price_terms(
        mark.price, order.side, order.quantity, config.costs
    )
    with localcontext(indicator_context()):
        fees = commission + directional_fee + fixed
    return _quote_risk(
        ledger,
        order.symbol,
        order.side,
        order.quantity,
        notional,
        fees,
        marks,
        order.updated_at,
        config.risk,
    )


def _quote_risk(
    ledger: Ledger,
    symbol: str,
    side: Side,
    quantity: int,
    notional: Decimal,
    fees: Decimal,
    marks: tuple[Mark, ...],
    at: EventTime,
    risk: RiskSpec,
) -> str | None:
    risk.__post_init__()
    symbol_value(symbol)
    value_ledger(ledger, marks, at)
    prices = {m.symbol: m.price for m in marks}
    if symbol not in prices:
        raise BacktestError("risk requires known symbol mark")
    if notional > risk.max_order_notional:
        return "max_order_notional"
    if side is Side.SELL and quantity > ledger.quantity(symbol):
        return "insufficient_sellable_quantity"
    with localcontext(indicator_context()):
        cash_after = ledger.cash + (-notional if side is Side.BUY else notional) - fees
        if cash_after < 0:
            return "insufficient_cash_including_fees"
        quantities = {p.symbol: p.quantity for p in ledger.positions}
        quantities[symbol] = quantities.get(symbol, 0) + (
            quantity if side is Side.BUY else -quantity
        )
        values = {s: money(q * prices[s]) for s, q in quantities.items() if q}
        market_value = sum(values.values(), Decimal(0))
        equity = cash_after + market_value
        if side is Side.BUY:
            if cash_after < risk.minimum_cash:
                return "minimum_cash"
            if len(values) > risk.max_positions:
                return "max_positions"
            if equity <= 0:
                return "nonpositive_equity"
            if market_value > equity * risk.max_gross_weight:
                return "max_gross_weight"
            for value in values.values():
                if value > equity * risk.max_single_weight:
                    return "max_single_weight"
    return None


def attempt_fill(
    order: Order,
    at: EventTime,
    reference: Decimal,
    capacity: int,
    tradable: bool,
    config: BacktestConfig,
    ledger: Ledger,
    marks: tuple[Mark, ...],
    fill_id: int,
) -> tuple[Fill | None, str]:
    """Single attempt: capacity partial fills; cash/risk shortages reject, never resize."""
    integer(capacity, "capacity", 0)
    if type(tradable) is not bool:
        raise BacktestError("tradable must be boolean")
    config.__post_init__()
    if order.quantity % config.lot_size:
        return None, "lot_size"
    quantity = min(order.remaining, capacity) // config.lot_size * config.lot_size
    if not tradable or not quantity:
        return None, "no_synthetic_liquidity"
    fill = price_fill(order, at, reference, quantity, config.costs, fill_id)
    reason = risk_reason(ledger, fill, marks, config.risk)
    return (None, reason) if reason else (fill, "executed")
