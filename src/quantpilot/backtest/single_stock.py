"""Single-stock close-signal/next-open research simulation and buy-and-hold baseline."""

from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal, DecimalException, localcontext
from enum import StrEnum

from quantpilot.backtest.ashare import (
    ActionPosting,
    CorporateAction,
    CostMode,
    SignalMode,
    ex_reference_price,
    post_entitlement,
    price_limits,
    transfer_bps_for,
)
from quantpilot.backtest.contracts import CENT, TICK, BacktestError, CostSpec, Side, money, number
from quantpilot.backtest.execution import order_fees, price_terms
from quantpilot.backtest.performance import Performance, calculate_performance
from quantpilot.data.contracts import OHLCVBar, StockSymbol
from quantpilot.indicators.algorithms import ma
from quantpilot.indicators.precision import indicator_context

__all__ = [
    "LOT_SIZE",
    "MAX_SHARES",
    "CorporateAction",
    "CostMode",
    "DailyEquity",
    "OrderOutcome",
    "OrderStatus",
    "PortfolioResult",
    "SignalMode",
    "SingleStockConfig",
    "SingleStockResult",
    "StrategyKind",
    "Trade",
    "execute_open_order",
    "price_limits",
    "run_single_stock_backtest",
]

LOT_SIZE = 100
_BPS = Decimal(10000)
MAX_SHARES = 10**9  # Shared price_terms quantity bound.
_MAX_REFERENCE = Decimal("1e12")
_ASSUMPTIONS = (
    "Signals use the current close. Orders are sized in 100-share lots using that close, "
    "including modeled fees and slippage. The next observed open provides one chance to fill "
    "the full order if cash permits. Opening liquidity is assumed, independent of full-day "
    "volume. One fee rate applies to both sides. Prices use a 0.0001 tick and cash uses cents. "
    "Positions are marked at each close, with no terminal liquidation. The model omits "
    "corporate actions, exchange price-limit checks and actual opening liquidity constraints."
)


class StrategyKind(StrEnum):
    ABOVE_MA = "above_ma"
    MA_CROSS = "ma_cross"


class OrderStatus(StrEnum):
    FILLED = "filled"
    INSUFFICIENT_AT_SIGNAL = "insufficient_at_signal"
    INSUFFICIENT_AT_OPEN = "insufficient_at_open"
    PENDING = "pending"
    LIMIT_UP_BLOCKED = "limit_up_blocked"
    LIMIT_DOWN_BLOCKED = "limit_down_blocked"
    SUSPENDED_AT_OPEN = "suspended_at_open"


@dataclass(frozen=True, slots=True)
class SingleStockConfig:
    strategy: StrategyKind = StrategyKind.ABOVE_MA
    ma_window: int = 20
    fast_window: int = 5
    slow_window: int = 20
    initial_cash: Decimal = Decimal("100000.00")
    fee_bps: Decimal = Decimal(10)
    slippage_bps: Decimal = Decimal(10)
    cost_mode: CostMode = CostMode.SYMMETRIC_BPS
    commission_bps: Decimal = Decimal("1.5")
    minimum_commission: Decimal = Decimal("5.00")
    stamp_duty_bps: Decimal = Decimal("5.0")
    transfer_fee_bps: Decimal | None = None
    enforce_price_limits: bool = False
    signal_mode: SignalMode = SignalMode.RAW
    annual_risk_free_rate: Decimal = Decimal(0)

    def __post_init__(self) -> None:
        if not isinstance(self.strategy, StrategyKind):
            raise BacktestError("strategy must be a StrategyKind")
        for name in ("ma_window", "fast_window", "slow_window"):
            value = getattr(self, name)
            if type(value) is not int or value < 1:
                raise BacktestError(f"{name} must be a positive integer")
        if self.fast_window >= self.slow_window:
            raise BacktestError("fast_window must be smaller than slow_window")
        number(self.initial_cash, "initial_cash", CENT, Decimal("1e15"))
        if self.initial_cash != money(self.initial_cash):
            raise BacktestError("initial_cash must have cent precision")
        if not isinstance(self.cost_mode, CostMode) or not isinstance(self.signal_mode, SignalMode):
            raise BacktestError("cost_mode and signal_mode require explicit supported modes")
        if type(self.enforce_price_limits) is not bool:
            raise BacktestError("enforce_price_limits must be bool")
        number(self.minimum_commission, "minimum_commission", high=Decimal("1e9"))
        if self.minimum_commission != money(self.minimum_commission):
            raise BacktestError("minimum_commission must have cent precision")
        if self.transfer_fee_bps is not None:
            number(self.transfer_fee_bps, "transfer_fee_bps", high=Decimal(1000))
        if (
            not isinstance(self.annual_risk_free_rate, Decimal)
            or not self.annual_risk_free_rate.is_finite()
        ):
            raise BacktestError("annual_risk_free_rate must be a finite Decimal")
        for name in ("fee_bps", "slippage_bps", "commission_bps", "stamp_duty_bps"):
            number(getattr(self, name), name, Decimal(0), Decimal(1000))

    def costs_for(self, symbol: StockSymbol) -> CostSpec:
        """Resolve the scenario at the symbol boundary. Sell-side transfer is added separately."""
        with localcontext(indicator_context()):
            standard = self.cost_mode is CostMode.A_SHARE_STANDARD
            transfer = self.transfer_fee_bps
            if transfer is None:
                transfer = transfer_bps_for(symbol)
            return CostSpec(
                commission_rate=(self.commission_bps if standard else self.fee_bps) / _BPS,
                minimum_commission=self.minimum_commission if standard else Decimal(0),
                buy_fee_rate=transfer / _BPS if standard else Decimal(0),
                sell_fee_rate=self.stamp_duty_bps / _BPS if standard else Decimal(0),
                slippage_rate=self.slippage_bps / _BPS,
            )


@dataclass(frozen=True, slots=True)
class DailyEquity:
    day: date
    close: Decimal
    cash: Decimal
    shares: int
    market_value: Decimal
    equity: Decimal


@dataclass(frozen=True, slots=True)
class Trade:
    signal_day: date
    fill_day: date
    side: Side
    shares: int
    open_price: Decimal
    fill_price: Decimal
    fees: Decimal
    slippage: Decimal
    cash_after: Decimal
    shares_after: int
    stamp_duty: Decimal = Decimal("0.00")
    transfer_fee: Decimal = Decimal("0.00")

    @property
    def commission(self) -> Decimal:
        """Return the broker commission included in the total fee debit."""
        with localcontext(indicator_context()):
            return self.fees - self.stamp_duty - self.transfer_fee


@dataclass(frozen=True, slots=True)
class OrderOutcome:
    signal_day: date
    side: Side
    shares: int
    status: OrderStatus
    reference_close: Decimal
    attempt_day: date | None = None
    open_price: Decimal | None = None


@dataclass(frozen=True, slots=True)
class PortfolioResult:
    daily: tuple[DailyEquity, ...]
    trades: tuple[Trade, ...]
    orders: tuple[OrderOutcome, ...]
    total_return: Decimal
    max_drawdown: Decimal
    total_fees: Decimal
    total_slippage: Decimal
    action_postings: tuple[ActionPosting, ...] = ()
    annual_risk_free_rate: Decimal = Decimal(0)
    performance: Performance = field(init=False)

    def __post_init__(self) -> None:
        if not self.daily:
            raise BacktestError("performance requires at least one closing observation")
        stats = calculate_performance(
            self.daily,
            self.daily[0].equity,
            self.max_drawdown,
            self.settled_sell_pnls,
            self.annual_risk_free_rate,
        )
        object.__setattr__(self, "performance", stats)

    @property
    def settled_sell_pnls(self) -> tuple[Decimal, ...]:
        """Each full liquidation restores all-cash wealth, including intervening dividends."""
        cash_at_entry = self.daily[0].equity
        pnls = []
        with localcontext(indicator_context()):
            for trade in self.trades:
                if trade.side is Side.SELL:
                    pnls.append(trade.cash_after - cash_at_entry)
                    cash_at_entry = trade.cash_after
        return tuple(pnls)

    @property
    def trade_count(self) -> int:
        """Count successful individual executions."""
        return len(self.trades)

    @property
    def final_equity(self) -> Decimal:
        """Return the last observed closing equity."""
        return self.daily[-1].equity


@dataclass(frozen=True, slots=True)
class SingleStockResult:
    symbol: StockSymbol
    config: SingleStockConfig
    strategy: PortfolioResult
    benchmark: PortfolioResult
    assumptions: str = _ASSUMPTIONS


@dataclass(frozen=True, slots=True)
class _Quote:
    price: Decimal
    notional: Decimal
    fees: Decimal
    slippage: Decimal
    stamp_duty: Decimal
    transfer_fee: Decimal


def _quote(reference: Decimal, side: Side, shares: int, costs: CostSpec) -> _Quote:
    price, notional, commission, directional, fixed, slippage = price_terms(
        reference, side, shares, costs
    )
    stamp = directional if side is Side.SELL else Decimal("0.00")
    transfer = directional if side is Side.BUY else money(notional * costs.buy_fee_rate)
    return _Quote(price, notional, commission + stamp + transfer + fixed, slippage, stamp, transfer)


def _affordable_shares(close: Decimal, cash: Decimal, costs: CostSpec) -> int:
    lot = _quote(close, Side.BUY, LOT_SIZE, costs)
    if cash < lot.notional + lot.fees:
        return 0
    # Fees apply to the full order and round once, so lot fees cannot be multiplied.
    max_lots = MAX_SHARES // LOT_SIZE
    upper = min(int(cash // lot.notional), max_lots)
    lower = 1
    while lower < upper:
        middle = (lower + upper + 1) // 2
        notional = lot.notional * middle
        if notional + sum(order_fees(notional, Side.BUY, costs)) <= cash:
            lower = middle
        else:
            upper = middle - 1
    if lower == max_lots:
        # On a 100-share lot the tick makes notional cent-exact. Quote the next lot
        # using the same whole-order fee rounding without exceeding the quote contract.
        next_notional = lot.notional * (lower + 1)
        if next_notional + sum(order_fees(next_notional, Side.BUY, costs)) <= cash:
            raise BacktestError("affordable order exceeds the supported share quantity")
    return lower * LOT_SIZE


def execute_open_order(
    order: OrderOutcome,
    bar: OHLCVBar,
    cash: Decimal,
    shares: int,
    costs: CostSpec,
    limits: tuple[Decimal, Decimal] | None,
    *,
    buy_budget: Decimal | None = None,
) -> tuple[OrderOutcome, Trade | None]:
    """Attempt one opening fill, optionally sizing a rotation buy from settled cash."""
    attempted = replace(order, attempt_day=bar.trade_date, open_price=bar.open)
    if limits is not None:
        down, up = limits
        if order.side is Side.BUY and bar.open >= up:
            return replace(attempted, status=OrderStatus.LIMIT_UP_BLOCKED), None
        if order.side is Side.SELL and bar.open <= down:
            return replace(attempted, status=OrderStatus.LIMIT_DOWN_BLOCKED), None
    # A sell liquidates the overnight position including any ex-date entitlement.
    quantity = shares if order.side is Side.SELL else order.shares
    if order.side is Side.BUY and buy_budget is not None:
        quantity = _affordable_shares(bar.open, min(buy_budget, cash), costs)
        attempted = replace(attempted, shares=quantity)
        if quantity == 0:
            return replace(attempted, status=OrderStatus.INSUFFICIENT_AT_OPEN), None
    quote = _quote(bar.open, order.side, quantity, costs)
    direction = 1 if order.side is Side.BUY else -1
    cash_after = cash - direction * quote.notional - quote.fees
    shares_after = shares + direction * quantity
    filled = cash_after >= 0 and shares_after >= 0
    outcome = replace(
        attempted,
        status=OrderStatus.FILLED if filled else OrderStatus.INSUFFICIENT_AT_OPEN,
    )
    if not filled:
        return outcome, None
    return outcome, Trade(
        order.signal_day,
        bar.trade_date,
        order.side,
        quantity,
        bar.open,
        quote.price,
        quote.fees,
        quote.slippage,
        cash_after,
        shares_after,
        quote.stamp_duty,
        quote.transfer_fee,
    )


def _signal_ma(
    closes: tuple[Decimal, ...], window: int, factors: tuple[Decimal, ...] | None
) -> tuple[Decimal | None, ...]:
    if factors is None:
        return ma(closes, window)
    values: list[Decimal | None] = []
    for end, anchor in enumerate(factors):
        start = end + 1 - window
        if start < 0:
            values.append(None)
            continue
        # Only this MA window contributes. Each decision has its own as-of anchor.
        adjusted = tuple(closes[k] * (factors[k] / anchor) for k in range(start, end + 1))
        values.append(ma(adjusted, window)[-1])
    return tuple(values)


def _strategy_signals(
    closes: tuple[Decimal, ...], config: SingleStockConfig, factors: tuple[Decimal, ...] | None
) -> tuple[Side | None, ...]:
    if config.strategy is StrategyKind.ABOVE_MA:
        # The current adjusted price goes through the same Decimal policy as its MA.
        signal_closes = closes if factors is None else tuple(+close for close in closes)
        return tuple(
            None if average is None else Side.BUY if close > average else Side.SELL
            for close, average in zip(
                signal_closes, _signal_ma(closes, config.ma_window, factors), strict=True
            )
        )

    fast = _signal_ma(closes, config.fast_window, factors)
    slow = _signal_ma(closes, config.slow_window, factors)
    previous: int | None = None
    signals: list[Side | None] = []
    for fast_value, slow_value in zip(fast, slow, strict=True):
        signal = None
        if fast_value is not None and slow_value is not None:
            current = int(fast_value > slow_value) - int(fast_value < slow_value)
            if previous is not None:
                if previous <= 0 < current:
                    signal = Side.BUY
                elif previous >= 0 > current:
                    signal = Side.SELL
            previous = current
        signals.append(signal)
    return tuple(signals)


def _simulate(
    bars: tuple[OHLCVBar, ...],
    signals: tuple[Side | None, ...],
    config: SingleStockConfig,
    costs: CostSpec,
    actions: dict[date, CorporateAction],
) -> PortfolioResult:
    cash = peak = money(config.initial_cash)
    shares = 0
    max_drawdown = Decimal(0)
    pending: OrderOutcome | None = None
    daily: list[DailyEquity] = []
    trades: list[Trade] = []
    orders: list[OrderOutcome] = []
    postings: list[ActionPosting] = []

    for index, (bar, signal) in enumerate(zip(bars, signals, strict=True)):
        action = actions.get(bar.trade_date)
        limits = None
        if index and config.enforce_price_limits and (action is not None or pending is not None):
            reference = bars[index - 1].close
            if action is not None:
                reference = ex_reference_price(reference, action)
            limits = price_limits(bar.symbol, reference)
        if action is not None:
            posting = post_entitlement(action, shares, MAX_SHARES)
            postings.append(posting)
            shares = posting.shares_after
            cash += posting.cash_dividend
        if pending is not None:
            outcome, trade = execute_open_order(pending, bar, cash, shares, costs, limits)
            orders.append(outcome)
            pending = None
            if trade is not None:
                cash, shares = trade.cash_after, trade.shares_after
                trades.append(trade)

        if (signal is Side.BUY and shares == 0) or (signal is Side.SELL and shares > 0):
            quantity = shares if signal is Side.SELL else _affordable_shares(bar.close, cash, costs)
            status = OrderStatus.PENDING if quantity else OrderStatus.INSUFFICIENT_AT_SIGNAL
            order = OrderOutcome(bar.trade_date, signal, quantity, status, bar.close)
            if quantity:
                pending = order
            else:
                orders.append(order)

        value = money(bar.close * shares)
        equity = cash + value
        daily.append(DailyEquity(bar.trade_date, bar.close, cash, shares, value, equity))
        peak = max(peak, equity)
        max_drawdown = max(max_drawdown, (peak - equity) / peak)

    if pending is not None:
        orders.append(pending)
    history = tuple(daily)
    return PortfolioResult(
        history,
        tuple(trades),
        tuple(orders),
        (daily[-1].equity - config.initial_cash) / config.initial_cash,
        max_drawdown,
        sum((trade.fees for trade in trades), Decimal("0.00")),
        sum((trade.slippage for trade in trades), Decimal("0.00")),
        tuple(postings),
        config.annual_risk_free_rate,
    )


_DEFAULT_CONFIG = SingleStockConfig()


def run_single_stock_backtest(
    bars: tuple[OHLCVBar, ...],
    config: SingleStockConfig = _DEFAULT_CONFIG,
    *,
    adj_factors: tuple[Decimal, ...] | None = None,
    corporate_actions: tuple[CorporateAction, ...] = (),
) -> SingleStockResult:
    """Replay one immutable date-ascending bar series assumed to be unadjusted CNY prices.

    Buy-and-hold targets a position from the first close and retries at later closes
    after a rejected order, using the same cash and cost model.
    Above-MA targets cash at equality or below, and may submit again after a rejected buy.
    Dual MA requires two defined consecutive comparisons and signals only on a cross.
    """
    if not isinstance(config, SingleStockConfig):
        raise BacktestError("config must be a SingleStockConfig")
    if not isinstance(bars, tuple) or not bars:
        raise BacktestError("bars must be a nonempty tuple of OHLCVBar observations")
    first = bars[0]
    if not isinstance(first, OHLCVBar):
        raise BacktestError("bars must contain only OHLCVBar observations")
    previous_day: date | None = None
    for bar in bars:
        if not isinstance(bar, OHLCVBar) or bar.symbol != first.symbol:
            raise BacktestError("bars must contain OHLCVBar observations for one stock")
        if previous_day is not None and bar.trade_date <= previous_day:
            raise BacktestError("bar dates must be strictly increasing")
        number(bar.open, "open", TICK, _MAX_REFERENCE)
        number(bar.close, "close", TICK, _MAX_REFERENCE)
        previous_day = bar.trade_date

    if adj_factors is not None and (
        not isinstance(adj_factors, tuple)
        or len(adj_factors) != len(bars)
        or any(not isinstance(f, Decimal) or not f.is_finite() or f <= 0 for f in adj_factors)
    ):
        raise BacktestError("adj_factors must supply one positive finite Decimal per bar")
    if config.signal_mode is SignalMode.DYNAMIC_QFQ and adj_factors is None:
        raise BacktestError("dynamic QFQ requires observed adj_factors")
    if not isinstance(corporate_actions, tuple) or any(
        not isinstance(action, CorporateAction) for action in corporate_actions
    ):
        raise BacktestError("corporate_actions must be a tuple of CorporateAction records")
    actions = {a.ex_date: a for a in corporate_actions}
    if len(actions) != len(corporate_actions) or actions.keys() - {b.trade_date for b in bars}:
        raise BacktestError("corporate actions require unique observed ex_dates")
    try:
        with localcontext(indicator_context()):
            costs = config.costs_for(first.symbol)
            factors = adj_factors if config.signal_mode is SignalMode.DYNAMIC_QFQ else None
            signals = _strategy_signals(tuple(bar.close for bar in bars), config, factors)
            benchmark = (Side.BUY,) * len(bars)
            assumptions = _ASSUMPTIONS
            if (
                config.cost_mode is CostMode.A_SHARE_STANDARD
                or config.enforce_price_limits
                or actions
                or factors
            ):
                assumptions = (
                    "Orders attempt a full fill at the next observed raw open. "
                    "Costs, opening limits and signal basis follow the selected configuration. "
                    "Only explicit ex-date records credit overnight holders."
                )
            return SingleStockResult(
                first.symbol,
                config,
                _simulate(bars, signals, config, costs, actions),
                _simulate(bars, benchmark, config, costs, actions),
                assumptions,
            )
    except DecimalException as exc:
        raise BacktestError("inputs exceed the fixed Decimal calculation policy") from exc
