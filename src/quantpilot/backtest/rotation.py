"""Close decisions, next-session opening auctions and relative return attribution."""

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import ROUND_DOWN, Decimal, DecimalException, localcontext
from typing import NamedTuple

from quantpilot.backtest.ashare import (
    ActionPosting,
    CorporateAction,
    ex_reference_price,
    post_entitlement,
    price_limits,
)
from quantpilot.backtest.contracts import CENT, TICK, BacktestError, Side, integer, money, number
from quantpilot.backtest.performance import EquityObservation, Performance, calculate_performance
from quantpilot.backtest.single_stock import (
    MAX_SHARES,
    OrderOutcome,
    OrderStatus,
    SingleStockConfig,
    Trade,
    execute_open_order,
)
from quantpilot.data.contracts import OHLCVBar, StockSymbol
from quantpilot.indicators.precision import indicator_context
from quantpilot.screener.multi_factor import (
    CrossSection,
    MultiFactorRule,
    SelectionStatus,
    select_cross_section,
)
from quantpilot.screener.service import DailyHistory
from quantpilot.screener.synthetic_universe import SyntheticUniverse


@dataclass(frozen=True, slots=True)
class AttributionPoint:
    day: date
    portfolio_equity: Decimal
    benchmark_equity: Decimal
    traded_notional: Decimal = Decimal(0)


@dataclass(frozen=True, slots=True)
class RelativePerformance:
    cumulative_excess: tuple[Decimal, ...]
    annualized_excess: Decimal | None
    information_ratio: Decimal | None
    two_sided_turnover: Decimal


def attribute_rotation(points: tuple[AttributionPoint, ...]) -> RelativePerformance:
    """Compare common-start close values; sum both sides of turnover against prior NAV."""
    if not points:
        raise BacktestError("超额归因至少需要一条组合与基准观测")
    initial = points[0].portfolio_equity
    for i, p in enumerate(points):
        if type(p.day) is not date or (i and p.day <= points[i - 1].day):
            raise BacktestError("组合估值日期须严格递增")
        for amount in (p.portfolio_equity, p.benchmark_equity, p.traded_notional):
            if not isinstance(amount, Decimal) or not amount.is_finite() or amount < 0:
                raise BacktestError("净值与成交额须为有限非负 Decimal")
    if initial != points[0].benchmark_equity:
        raise BacktestError("组合与基准须使用相同起始净值")
    if initial <= 0 or points[0].traded_notional:
        raise BacktestError("首日须为正的起始资金且尚未执行调仓")
    try:
        with localcontext(indicator_context()):
            active: list[Decimal] = []
            turnover = Decimal(0)
            defined = True
            for prev, curr in zip(points[:-1], points[1:], strict=True):
                if prev.portfolio_equity:
                    turnover += curr.traded_notional / prev.portfolio_equity
                elif curr.traded_notional:
                    raise BacktestError("前期净值为零，无法计算成交额换手率")
                if prev.portfolio_equity and prev.benchmark_equity:
                    active.append(
                        (curr.portfolio_equity - prev.portfolio_equity) / prev.portfolio_equity
                        - (curr.benchmark_equity - prev.benchmark_equity) / prev.benchmark_equity
                    )
                else:
                    defined = False
            cumulative = tuple((p.portfolio_equity - p.benchmark_equity) / initial for p in points)
            periods = len(points) - 1
            annual = ir = None
            if periods >= 2:
                exponent = Decimal(252) / periods
                annual = (points[-1].portfolio_equity / initial) ** exponent - (
                    points[-1].benchmark_equity / initial
                ) ** exponent
                if defined:
                    # Center first to preserve zero tracking error for constant active returns.
                    offsets = [r - active[0] for r in active]
                    mean_offset = sum(offsets, Decimal(0)) / periods
                    variance = sum(((v - mean_offset) ** 2 for v in offsets), Decimal(0)) / (
                        periods - 1
                    )
                    if variance:
                        ir = (active[0] + mean_offset) * 252 / (variance * 252).sqrt()
            return RelativePerformance(cumulative, annual, ir, turnover)
    except DecimalException as exc:
        raise BacktestError("超额归因超出固定 Decimal 计算范围") from exc


@dataclass(frozen=True, slots=True)
class Position:
    symbol: str
    shares: int
    mark: Decimal
    suspended: bool


@dataclass(frozen=True, slots=True)
class RotationDay:
    day: date
    cash: Decimal
    positions: tuple[Position, ...]
    equity: Decimal
    benchmark_equity: Decimal
    traded_notional: Decimal


@dataclass(frozen=True, slots=True)
class RotationOrder:
    symbol: str
    signal_day: date
    side: Side
    reference_close: Decimal
    attempt_day: date | None = None
    status: OrderStatus = OrderStatus.PENDING
    budget: Decimal | None = None
    trade: Trade | None = None


@dataclass(frozen=True, slots=True)
class RotationResult:
    daily: tuple[RotationDay, ...]
    decisions: tuple[CrossSection, ...]
    orders: tuple[RotationOrder, ...]
    postings: tuple[tuple[str, ActionPosting], ...]
    performance: Performance
    benchmark_performance: Performance
    max_drawdown: Decimal
    benchmark_max_drawdown: Decimal
    relative: RelativePerformance

    @property
    def order_counts(self) -> dict[OrderStatus, int]:
        counts = Counter(order.status for order in self.orders)
        return {s: counts[s] for s in OrderStatus if s is not OrderStatus.INSUFFICIENT_AT_SIGNAL}


@dataclass(slots=True)
class _Market:
    histories: tuple[DailyHistory, ...]
    days: tuple[date, ...]
    bars: dict[date, dict[str, OHLCVBar]]
    actions: dict[date, dict[str, CorporateAction]]
    index: dict[date, Decimal]


def _market(
    pool: SyntheticUniverse | tuple[DailyHistory, ...],
    corporate_actions: Mapping[str, tuple[CorporateAction, ...]] | None,
) -> _Market:
    index: dict[date, Decimal] = {}
    if isinstance(pool, SyntheticUniverse):
        if corporate_actions is not None:
            raise BacktestError("合成池使用样本随附的显式公司行动")
        histories = tuple(member.history for member in pool.members)
        corporate_actions = {m.history.code: m.corporate_actions for m in pool.members}
        previous = None
        for day, close in pool.benchmark.points:
            if type(day) is not date or (previous is not None and previous >= day):
                raise BacktestError("合成宽基日期须严格递增")
            number(close, "benchmark close", TICK)
            index[day] = close
            previous = day
        if not index:
            raise BacktestError("合成宽基没有观测")
    elif isinstance(pool, tuple):
        histories = pool
    else:
        raise BacktestError("请选择合成池或本机日线序列")
    codes: set[str] = set()
    bars: dict[date, dict[str, OHLCVBar]] = {}
    for history in histories:
        if not isinstance(history, DailyHistory) or history.code in codes:
            raise BacktestError("股票池需要唯一证券的 DailyHistory")
        StockSymbol.parse(history.code)
        codes.add(history.code)
        previous = None
        for row in history.rows:
            if row.bar is None or (previous is not None and previous >= row.trade_date):
                raise BacktestError(f"{history.code} 需要日期严格递增的完整 OHLCV")
            number(row.bar.open, "open", TICK, Decimal("1e12"))
            number(row.close, "close", TICK, Decimal("1e12"))
            bars.setdefault(row.trade_date, {})[history.code] = row.bar
            previous = row.trade_date
    if not bars:
        raise BacktestError("池内无可估值的日线观测")
    days = bars.keys() | index.keys()
    actions: dict[date, dict[str, CorporateAction]] = {}
    for code, events in (corporate_actions or {}).items():
        if code not in codes:
            raise BacktestError("公司行动的证券须来自本池")
        for action in events:
            if not isinstance(action, CorporateAction) or action.ex_date not in days:
                raise BacktestError("公司行动必须对应组合估值日")
            batch = actions.setdefault(action.ex_date, {})
            if code in batch:
                raise BacktestError(f"{code} {action.ex_date} 公司行动重复")
            batch[code] = action
    return _Market(histories, tuple(sorted(days)), bars, actions, index)


@dataclass(slots=True)
class _Benchmark:
    initial: Decimal
    index_anchor: Decimal | None
    units: dict[str, Decimal]
    cash: Decimal = Decimal(0)

    @classmethod
    def start(cls, market: _Market, initial: Decimal, code: str | None) -> "_Benchmark":
        first = market.days[0]
        if market.index and code is None:
            if first not in market.index:
                raise BacktestError("合成宽基缺少首个估值日的观测")
            return cls(initial, market.index[first], {})
        bars = market.bars.get(first, {})
        if code is not None and (not isinstance(code, str) or code not in bars):
            raise BacktestError("基准须选择本池首日有报价的证券代码")
        members = (code,) if code is not None else tuple(sorted(bars))
        if not members:
            raise BacktestError("首日无可用的等权基准成分")
        return cls(initial, None, {c: initial / len(members) / bars[c].close for c in members})

    def credit(self, code: str, action: CorporateAction) -> None:
        if code in self.units:
            self.cash += self.units[code] * action.cash_dividend_per_share
            self.units[code] *= action.split_ratio

    def value(self, index_close: Decimal | None, marks: dict[str, Decimal]) -> Decimal:
        if self.index_anchor is not None:
            assert index_close is not None
            return money(self.initial * index_close / self.index_anchor)
        return money(self.cash + sum((q * marks[c] for c, q in self.units.items()), Decimal(0)))


@dataclass(slots=True)
class _Account:
    cash: Decimal
    shares: dict[str, int] = field(default_factory=dict)
    basis: dict[str, Decimal] = field(default_factory=dict)
    realized: list[Decimal] = field(default_factory=list)
    postings: list[tuple[str, ActionPosting]] = field(default_factory=list)

    def credit(self, code: str, action: CorporateAction) -> None:
        if code in self.shares:
            posting = post_entitlement(action, self.shares[code], MAX_SHARES)
            self.postings.append((code, posting))
            self.shares[code] = posting.shares_after
            self.cash += posting.cash_dividend
            self.basis[code] -= posting.cash_dividend

    def settle(self, code: str, trade: Trade) -> None:
        change = trade.cash_after - self.cash
        self.cash = trade.cash_after
        if trade.side is Side.BUY:
            self.shares[code] = trade.shares_after
            self.basis[code] = -change
        else:
            del self.shares[code]
            self.realized.append(change - self.basis.pop(code))


def _at_open(
    orders: tuple[RotationOrder, ...],
    day: date,
    bars: dict[str, OHLCVBar],
    marks: dict[str, Decimal],
    account: _Account,
    config: SingleStockConfig,
) -> tuple[list[RotationOrder], Decimal]:
    outcomes = []
    notional = Decimal(0)
    for i, order in enumerate(orders):
        code = order.symbol
        # Orders contain all sells first, then buys in the original cross-section rank order.
        budget = (
            (account.cash / (len(orders) - i)).quantize(CENT, rounding=ROUND_DOWN)
            if order.side is Side.BUY
            else None
        )
        attempted = replace(order, attempt_day=day, budget=budget)
        bar = bars.get(code)
        if bar is None:
            outcomes.append(replace(attempted, status=OrderStatus.SUSPENDED_AT_OPEN))
            continue
        limits = price_limits(bar.symbol, marks[code]) if config.enforce_price_limits else None
        shares = account.shares.get(code, 0)
        outcome, trade = execute_open_order(
            OrderOutcome(order.signal_day, order.side, shares, order.status, order.reference_close),
            bar,
            account.cash,
            shares,
            config.costs_for(bar.symbol),
            limits,
            buy_budget=budget,
        )
        if trade is not None:
            account.settle(code, trade)
            notional += money(trade.fill_price * trade.shares)
        outcomes.append(replace(attempted, status=outcome.status, trade=trade))
    return outcomes, notional


def _new_orders(
    snapshot: CrossSection, shares: dict[str, int], marks: dict[str, Decimal]
) -> tuple[RotationOrder, ...]:
    sells = sorted(shares.keys() - set(snapshot.targets))
    buys = [c for c in snapshot.targets if c not in shares]
    return tuple(
        RotationOrder(code, snapshot.as_of, side, marks[code])
        for side, codes in ((Side.SELL, sells), (Side.BUY, buys))
        for code in codes
    )


class _Close(NamedTuple):
    day: date
    equity: Decimal


def _drawdown(rows: tuple[EquityObservation, ...]) -> Decimal:
    peak = rows[0].equity
    drawdown = Decimal(0)
    for row in rows:
        peak = max(peak, row.equity)
        drawdown = max(drawdown, (peak - row.equity) / peak)
    return drawdown


def _simulate(
    market: _Market, rule: MultiFactorRule, every: int, config: SingleStockConfig, code: str | None
) -> RotationResult:
    initial = config.initial_cash
    account = _Account(initial)
    benchmark = _Benchmark.start(market, initial, code)
    marks: dict[str, Decimal] = {}
    index_close = None
    pending: tuple[RotationOrder, ...] = ()
    orders: list[RotationOrder] = []
    decisions: list[CrossSection] = []
    days: list[RotationDay] = []
    next_decision = 0
    for i, day in enumerate(market.days):
        bars = market.bars.get(day, {})
        for symbol, action in market.actions.get(day, {}).items():
            if symbol in marks:
                marks[symbol] = ex_reference_price(marks[symbol], action)
            account.credit(symbol, action)
            if i:
                benchmark.credit(symbol, action)
        outcomes, notional = _at_open(pending, day, bars, marks, account, config)
        orders.extend(outcomes)
        pending = ()
        marks.update((c, b.close) for c, b in bars.items())
        index_close = market.index.get(day, index_close)
        positions = tuple(
            Position(c, account.shares[c], marks[c], c not in bars) for c in sorted(account.shares)
        )
        value = sum((money(p.mark * p.shares) for p in positions), account.cash)
        days.append(
            RotationDay(
                day, account.cash, positions, value, benchmark.value(index_close, marks), notional
            )
        )
        if i >= next_decision:
            snapshot = select_cross_section(market.histories, day, rule)
            if decisions or any(
                c.status in (SelectionStatus.SELECTED, SelectionStatus.FILTERED)
                for c in snapshot.candidates
            ):
                decisions.append(snapshot)
                pending = _new_orders(snapshot, account.shares, marks)
                next_decision = i + every
    daily = tuple(days)
    benchmark_rows = tuple(_Close(row.day, row.benchmark_equity) for row in daily)
    dd, bench_dd = _drawdown(daily), _drawdown(benchmark_rows)
    risk_free = config.annual_risk_free_rate
    relative = attribute_rotation(
        tuple(
            AttributionPoint(row.day, row.equity, row.benchmark_equity, row.traded_notional)
            for row in daily
        )
    )
    return RotationResult(
        daily,
        tuple(decisions),
        (*orders, *pending),
        tuple(account.postings),
        calculate_performance(daily, initial, dd, tuple(account.realized), risk_free),
        calculate_performance(benchmark_rows, initial, bench_dd, (), risk_free),
        dd,
        bench_dd,
        relative,
    )


_DEFAULT_RULE = MultiFactorRule()
_DEFAULT_CONFIG = SingleStockConfig()


def run_rotation(
    pool: SyntheticUniverse | tuple[DailyHistory, ...],
    rule: MultiFactorRule = _DEFAULT_RULE,
    *,
    rebalance_every: int = 10,
    config: SingleStockConfig = _DEFAULT_CONFIG,
    benchmark_code: str | None = None,
    corporate_actions: Mapping[str, tuple[CorporateAction, ...]] | None = None,
) -> RotationResult:
    """Replay one source. Private histories support first-day constituents or a same-pool code.

    Only an embedded synthetic benchmark can supply an external price series.
    Explicit private ex-date records may be provided separately from the stored raw bars.
    """
    integer(rebalance_every, "rebalance_every")
    if not isinstance(rule, MultiFactorRule) or not isinstance(config, SingleStockConfig):
        raise BacktestError("轮动需要有效的选股及成本配置")
    try:
        with localcontext(indicator_context()):
            market = _market(pool, corporate_actions)
            return _simulate(market, rule, rebalance_every, config, benchmark_code)
    except DecimalException as exc:
        raise BacktestError("轮动账本超出固定 Decimal 计算范围") from exc
