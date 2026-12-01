"""As-of-date A-share cross sections computed on each stock's own observations."""

from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal, DecimalException, localcontext
from enum import StrEnum
from statistics import median

from quantpilot.backtest.ashare import SignalMode
from quantpilot.data.contracts import OHLCVBar, StockSymbol
from quantpilot.errors import DataValidationError
from quantpilot.indicators import atr, bollinger_bands, donchian_channel, roc
from quantpilot.indicators.algorithms import ma, rsi
from quantpilot.indicators.contracts import validate_period
from quantpilot.indicators.precision import indicator_context
from quantpilot.screener.service import DailyHistory, ScreenDay


class Channel(StrEnum):
    NONE = "无"
    DONCHIAN = "突破前期唐奇安上轨"
    BOLLINGER_MIDDLE = "站上布林中轨"
    BOLLINGER_UPPER = "站上布林上轨"


class Ranking(StrEnum):
    MOMENTUM = "ROC 动量降序"
    LOW_VOLATILITY = "ATR 占比升序"


class SelectionStatus(StrEnum):
    SELECTED = "入选 Top-K"
    OUTSIDE_TOP_K = "排名超出 Top-K"
    FILTERED = "条件未达标"
    WARMUP = "窗口预热不足"
    SUSPENDED_OR_NO_BAR = "停牌或当日缺行情"
    MISSING_INPUT = "缺少必要输入"


@dataclass(frozen=True, slots=True)
class MultiFactorRule:
    top_k: int = 3
    ranking: Ranking = Ranking.MOMENTUM
    signal_mode: SignalMode = SignalMode.RAW
    require_trend: bool = True
    ma_window: int = 20
    amount_window: int = 20
    min_median_amount_cny: Decimal | None = None
    channel: Channel = Channel.NONE
    donchian_window: int = 20
    bollinger_window: int = 20
    rsi_period: int = 14
    max_rsi: Decimal | None = None
    atr_period: int = 14
    max_atr_pct: Decimal | None = None
    roc_period: int = 20

    def __post_init__(self) -> None:
        for name in (
            "top_k",
            "ma_window",
            "amount_window",
            "donchian_window",
            "bollinger_window",
            "rsi_period",
            "atr_period",
            "roc_period",
        ):
            validate_period(getattr(self, name), name)
        if (
            not isinstance(self.ranking, Ranking)
            or not isinstance(self.channel, Channel)
            or not isinstance(self.signal_mode, SignalMode)
            or type(self.require_trend) is not bool
        ):
            raise DataValidationError("多因子规则的模式或开关无效")
        for value in (self.min_median_amount_cny, self.max_rsi, self.max_atr_pct):
            if value is not None and (
                not isinstance(value, Decimal) or not value.is_finite() or value < 0
            ):
                raise DataValidationError("多因子阈值须为非负有限 Decimal")
        if self.max_rsi is not None and self.max_rsi > 100:
            raise DataValidationError("RSI 上限不能超过 100")


@dataclass(frozen=True, slots=True)
class Readings:
    close: Decimal
    average: Decimal | None
    median_amount: Decimal | None
    donchian_upper: Decimal | None
    bollinger_middle: Decimal | None
    bollinger_upper: Decimal | None
    rsi: Decimal | None
    atr: Decimal | None
    atr_pct: Decimal | None
    roc: Decimal | None


@dataclass(frozen=True, slots=True)
class Candidate:
    symbol: str
    status: SelectionStatus
    reasons: tuple[str, ...]
    readings: Readings | None = None
    score: Decimal | None = None
    rank: int | None = None


@dataclass(frozen=True, slots=True)
class CrossSection:
    as_of: date
    candidates: tuple[Candidate, ...]
    targets: tuple[str, ...]


def _prices(rows: tuple[ScreenDay, ...], mode: SignalMode) -> tuple[OHLCVBar, ...]:
    result = []
    anchor = rows[-1].adj_factor
    for row in rows:
        bar = row.bar
        if bar is None:
            raise DataValidationError("多因子指标需要完整 OHLCV")
        if mode is SignalMode.DYNAMIC_QFQ:
            if anchor is None or row.adj_factor is None:
                raise DataValidationError("动态前复权需要逐日因子")
            scale = row.adj_factor / anchor
            bar = replace(
                bar,
                open=bar.open * scale,
                high=bar.high * scale,
                low=bar.low * scale,
                close=bar.close * scale,
            )
        result.append(bar)
    return tuple(result)


def _evaluate(history: DailyHistory, day: date, rule: MultiFactorRule) -> Candidate:
    rows = tuple(row for row in history.rows if row.trade_date <= day)
    code = history.code
    if any(a.trade_date >= b.trade_date for a, b in zip(rows[:-1], rows[1:], strict=True)):
        raise DataValidationError(f"{code} 的观测日期须唯一且递增")
    if not rows or rows[-1].trade_date != day:
        return Candidate(code, SelectionStatus.SUSPENDED_OR_NO_BAR, ("决策日无观测",))
    if any(r.bar is None for r in rows):
        return Candidate(code, SelectionStatus.MISSING_INPUT, ("缺完整 OHLCV",))
    if rule.signal_mode is SignalMode.DYNAMIC_QFQ and any(r.adj_factor is None for r in rows):
        return Candidate(code, SelectionStatus.MISSING_INPUT, ("缺逐日复权因子",))
    bars = _prices(rows, rule.signal_mode)
    prices = tuple(b.close for b in bars)
    close = prices[-1]
    middle, upper, _ = bollinger_bands(prices[-rule.bollinger_window :], rule.bollinger_window)
    ceiling = donchian_channel(bars[-rule.donchian_window - 1 :], rule.donchian_window)[0][-1]
    true_range = atr(bars, rule.atr_period)[-1]
    ratio = true_range / close if true_range is not None else None
    amounts = [r.amount for r in rows[-rule.amount_window :] if r.amount is not None]
    data = Readings(
        close,
        ma(prices[-rule.ma_window :], rule.ma_window)[-1],
        median(amounts) if len(amounts) == rule.amount_window else None,
        ceiling,
        middle[-1],
        upper[-1],
        rsi(prices, rule.rsi_period)[-1],
        true_range,
        ratio,
        roc(prices[-rule.roc_period - 1 :], rule.roc_period)[-1],
    )
    score = data.roc if rule.ranking is Ranking.MOMENTUM else ratio
    warmup = [] if score is not None else [f"{rule.ranking.value} 预热不足"]
    failures: list[str] = []

    def check(label: str, delta: Decimal | None, *, strict: bool = False) -> None:
        if delta is None:
            warmup.append(f"{label} 预热不足")
        elif delta < 0 or (strict and delta == 0):
            failures.append(f"{label}，差额 {delta}")

    if rule.require_trend:
        check("收盘 > MA", None if data.average is None else close - data.average, strict=True)
    if rule.channel is not Channel.NONE:
        band = {
            Channel.DONCHIAN: ceiling,
            Channel.BOLLINGER_MIDDLE: middle[-1],
            Channel.BOLLINGER_UPPER: upper[-1],
        }[rule.channel]
        check(rule.channel.value, None if band is None else close - band, strict=True)
    if rule.max_atr_pct is not None:
        check("ATR 占比上限", None if ratio is None else rule.max_atr_pct - ratio)
    if rule.max_rsi is not None:
        check("RSI 上限", None if data.rsi is None else rule.max_rsi - data.rsi)
    if rule.min_median_amount_cny is not None:
        if len(rows) >= rule.amount_window and data.median_amount is None:
            failures.append("窗口内缺成交额")
        else:
            check(
                "成交额中位数门槛",
                None
                if data.median_amount is None
                else data.median_amount - rule.min_median_amount_cny,
            )
    status = (
        SelectionStatus.WARMUP
        if warmup
        else SelectionStatus.FILTERED
        if failures
        else SelectionStatus.SELECTED
    )
    return Candidate(code, status, tuple(warmup + failures), data, score)


def select_cross_section(
    histories: tuple[DailyHistory, ...], as_of: date, rule: MultiFactorRule
) -> CrossSection:
    """Rank qualifying same-day observations and retain an audit row for every stock."""
    if type(as_of) is not date or not isinstance(rule, MultiFactorRule):
        raise DataValidationError("需要有效决策日期与多因子规则")
    codes = [str(StockSymbol.parse(h.code)) for h in histories]
    if len(set(codes)) != len(codes):
        raise DataValidationError("股票池包含重复证券")
    try:
        with localcontext(indicator_context()):
            rows = [_evaluate(h, as_of, rule) for h in sorted(histories, key=lambda h: h.code)]
            eligible = [
                (row.symbol, row.score)
                for row in rows
                if row.status is SelectionStatus.SELECTED and row.score is not None
            ]
            eligible.sort(key=lambda pair: pair[1], reverse=rule.ranking is Ranking.MOMENTUM)
            ranks = {symbol: i for i, (symbol, _) in enumerate(eligible, 1)}
            result = []
            for row in rows:
                rank = ranks.get(row.symbol)
                if rank is not None:
                    outside = rank > rule.top_k
                    row = replace(
                        row,
                        rank=rank,
                        status=SelectionStatus.OUTSIDE_TOP_K
                        if outside
                        else SelectionStatus.SELECTED,
                        reasons=(f"排名 {rank} 超过 Top-{rule.top_k}",) if outside else (),
                    )
                result.append(row)
            return CrossSection(
                as_of, tuple(result), tuple(code for code, _ in eligible[: rule.top_k])
            )
    except DecimalException as exc:
        raise DataValidationError("横截面计算超出固定 Decimal 范围") from exc
