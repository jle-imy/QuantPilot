"""Screen each watchlist member using the same point-in-time 20-bar rule."""

from bisect import bisect_right
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, DecimalException, localcontext
from enum import StrEnum
from operator import attrgetter
from re import fullmatch
from typing import NamedTuple, Protocol

from quantpilot.data.contracts import Adjustment, Market, OHLCVBar, StockSymbol
from quantpilot.errors import DataValidationError, IndicatorCalculationError
from quantpilot.indicators.algorithms import ma
from quantpilot.indicators.precision import PRECISION_POLICY, indicator_context
from quantpilot.screener.inputs import SYNTHETIC_SOURCE_ID, SyntheticBarVersion, SyntheticPool

RULE_VERSION = "after-close-sma20-median-v1"
WINDOW = 20
_A_SHARE_PREFIXES = {
    Market.SH: ("600", "601", "603", "605", "688"),
    Market.SZ: ("000", "001", "002", "003", "300", "301"),
    Market.BJ: ("920",),
}


def a_share_market(code: str) -> Market | None:
    """Resolve the exchange for the supported six-digit A-share prefixes."""
    if fullmatch(r"[0-9]{6}", code) is None:
        return None
    return next(
        (market for market, prefixes in _A_SHARE_PREFIXES.items() if code.startswith(prefixes)),
        None,
    )


def _decimal_text(value: Decimal | None) -> str | None:
    """Use a stable exponent marker even when the caller sets Decimal capitals to zero."""
    return None if value is None else str(value).upper()


class ScreenStatus(StrEnum):
    SELECTED = "selected"
    NOT_SELECTED = "not_selected"
    INDETERMINATE = "indeterminate"


@dataclass(frozen=True, slots=True)
class StockScreen:
    symbol: StockSymbol
    status: ScreenStatus
    reasons: tuple[str, ...]
    close: Decimal | None
    sma20: Decimal | None
    median_amount_cny: Decimal | None
    input_versions: tuple[SyntheticBarVersion, ...]

    @property
    def observation_count(self) -> int:
        return len(self.input_versions)

    def to_dict(self) -> dict[str, object]:
        return {
            "symbol": str(self.symbol),
            "status": self.status.value,
            "reasons": list(self.reasons),
            "observation_count": self.observation_count,
            "close": _decimal_text(self.close),
            "sma20": _decimal_text(self.sma20),
            "median_amount_cny": _decimal_text(self.median_amount_cny),
            "input_versions": [
                {
                    "trade_date": version.bar.trade_date.isoformat(),
                    "close": _decimal_text(version.bar.close),
                    "amount_cny": _decimal_text(version.bar.amount),
                    "available_at": version.snapshot.evidence.available_at.isoformat(),
                    "sealed_at": version.snapshot.sealed_at.isoformat(),
                    "revision": version.snapshot.revision,
                    "snapshot_id": version.snapshot.snapshot_id,
                }
                for version in self.input_versions
            ],
        }


@dataclass(frozen=True, slots=True)
class ScreenReport:
    screen_date: date
    cutoff: datetime
    min_median_amount_cny: Decimal
    results: tuple[StockScreen, ...]
    source_id: str = SYNTHETIC_SOURCE_ID

    def to_dict(self) -> dict[str, object]:
        counts = {
            status.value: sum(row.status == status for row in self.results)
            for status in ScreenStatus
        }
        return {
            "screen_date": self.screen_date.isoformat(),
            "cutoff": self.cutoff.isoformat(),
            "rule_version": RULE_VERSION,
            "parameters": {
                "window": WINDOW,
                "min_median_amount_cny": _decimal_text(self.min_median_amount_cny),
                "adjustment": Adjustment.NONE.value,
                "precision_policy": PRECISION_POLICY,
            },
            "is_synthetic": True,
            "source_id": self.source_id,
            "counts": {"total": len(self.results), **counts},
            "results": [row.to_dict() for row in self.results],
        }


class DailyObservation(Protocol):
    """Fields needed for the rule, in CNY/share and CNY."""

    @property
    def trade_date(self) -> date: ...

    @property
    def close(self) -> Decimal: ...

    @property
    def amount(self) -> Decimal | None: ...


class WindowDecision(NamedTuple):
    status: ScreenStatus
    reasons: tuple[str, ...]
    close: Decimal | None
    sma20: Decimal | None
    median_amount_cny: Decimal | None


@dataclass(frozen=True, slots=True)
class ScreenDay:
    trade_date: date
    close: Decimal
    amount: Decimal | None
    bar: OHLCVBar | None = None
    adj_factor: Decimal | None = None

    def __post_init__(self) -> None:
        if self.bar is not None and (
            not isinstance(self.bar, OHLCVBar)
            or self.bar.trade_date != self.trade_date
            or self.bar.close != self.close
            or self.bar.amount != self.amount
        ):
            raise DataValidationError("日线的日期、收盘价或成交额与 OHLCV 记录不一致。")
        if self.adj_factor is not None and (
            not isinstance(self.adj_factor, Decimal)
            or not self.adj_factor.is_finite()
            or self.adj_factor <= 0
        ):
            raise DataValidationError("复权因子 adj_factor 须为有限正十进制数。")


@dataclass(frozen=True, slots=True)
class DailyHistory:
    """Single-stock, date-sorted observations normalized by a source adapter."""

    code: str
    rows: tuple[ScreenDay, ...]

    def __post_init__(self) -> None:
        if len({row.adj_factor is not None for row in self.rows}) > 1:
            raise DataValidationError("同一段历史的 adj_factor 须全部提供或全部省略。")
        symbols = {row.bar.symbol for row in self.rows if row.bar is not None}
        if len(symbols) > 1:
            raise DataValidationError("OHLCV 日线的证券标识与该股历史不一致。")
        for symbol in symbols:
            market = a_share_market(self.code)
            if self.code != str(symbol) and (
                self.code != symbol.code or symbol.market is not market
            ):
                raise DataValidationError("OHLCV 日线的证券标识与该股历史不一致。")

    def screen(self, cutoff: date, threshold: Decimal) -> tuple[date | None, int, WindowDecision]:
        if cutoff > self.rows[-1].trade_date:
            raise DataValidationError("截止日期不能晚于已取得行情的最新日期。")
        end = bisect_right(self.rows, cutoff, key=attrgetter("trade_date"))
        window = self.rows[max(0, end - WINDOW) : end]
        day = window[-1].trade_date if window else None
        return day, len(window), evaluate_window(window, day or cutoff, threshold)


def _median_amount(window: tuple[DailyObservation, ...]) -> Decimal | None:
    amounts = sorted(bar.amount for bar in window if bar.amount is not None)
    if len(amounts) != WINDOW:
        return None
    try:
        with localcontext(indicator_context()):
            return (amounts[WINDOW // 2 - 1] + amounts[WINDOW // 2]) / 2
    except DecimalException as exc:
        raise IndicatorCalculationError("turnover median exceeds the fixed Decimal policy") from exc


def evaluate_window(
    window: tuple[DailyObservation, ...],
    screen_date: date,
    threshold: Decimal,
) -> WindowDecision:
    """Screen up to 20 ordered observations ending on or before the requested day."""
    if len(window) > WINDOW or any(
        bar.trade_date > screen_date or (i and window[i - 1].trade_date >= bar.trade_date)
        for i, bar in enumerate(window)
    ):
        raise DataValidationError("invalid screening window dates or length")
    if not isinstance(threshold, Decimal) or not threshold.is_finite() or threshold < 0:
        raise DataValidationError("min_median_amount_cny must be a finite nonnegative Decimal")
    status = ScreenStatus.INDETERMINATE
    close = window[-1].close if window and window[-1].trade_date == screen_date else None
    sma20 = median = None
    reasons: list[str] = []
    if close is None:
        reasons.append("no_bar_at_cutoff")
    elif len(window) < WINDOW:
        reasons.append("insufficient_history")
    else:
        sma20 = ma(tuple(bar.close for bar in window), WINDOW)[-1]
        assert sma20 is not None  # A full MA window has a defined final value.
        median = _median_amount(window)
        if median is None:
            reasons.append("missing_amount")
        else:
            if close <= sma20:
                reasons.append("close_not_above_sma20")
            if median < threshold:
                reasons.append("median_amount_below_threshold")
            if reasons:
                status = ScreenStatus.NOT_SELECTED
            else:
                status = ScreenStatus.SELECTED
                reasons.append("conditions_met")
    return WindowDecision(status, tuple(reasons), close, sma20, median)


def screen_pool(
    pool: SyntheticPool, screen_date: date, cutoff: datetime, min_median_amount_cny: Decimal
) -> ScreenReport:
    """Return all members in canonical symbol order, including members without a known bar."""
    if not isinstance(pool, SyntheticPool):
        raise DataValidationError("pool must be an explicit SyntheticPool")
    if (
        not isinstance(min_median_amount_cny, Decimal)
        or not min_median_amount_cny.is_finite()
        or min_median_amount_cny < 0
    ):
        raise DataValidationError("min_median_amount_cny must be a finite nonnegative Decimal")
    by_symbol: dict[StockSymbol, list[SyntheticBarVersion]] = {
        symbol: [] for symbol in pool.symbols
    }
    for version in pool.known_versions(screen_date, cutoff):
        by_symbol[version.bar.symbol].append(version)
    rows = []
    for symbol in sorted(by_symbol, key=str):
        history = sorted(by_symbol[symbol], key=lambda version: version.bar.trade_date)
        window = tuple(history[-WINDOW:])
        decision = evaluate_window(tuple(v.bar for v in window), screen_date, min_median_amount_cny)
        rows.append(StockScreen(symbol, *decision, window))
    return ScreenReport(screen_date, cutoff, min_median_amount_cny, tuple(rows), pool.source_id)
