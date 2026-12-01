"""Offline single-stock exchange rules and explicit ex-date entitlements."""

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, localcontext
from enum import StrEnum

from quantpilot.backtest.contracts import CENT, TICK, BacktestError, money, number
from quantpilot.data.contracts import Market, StockSymbol
from quantpilot.indicators.precision import indicator_context

SH_MAIN = ("600", "601", "603", "605")


class CostMode(StrEnum):
    SYMMETRIC_BPS = "symmetric_bps"
    A_SHARE_STANDARD = "a_share_standard"


class SignalMode(StrEnum):
    RAW = "raw"
    DYNAMIC_QFQ = "dynamic_qfq"


def transfer_bps_for(symbol: StockSymbol) -> Decimal:
    """Default two-sided transfer fee in the standard scenario."""
    if symbol.market is Market.SH and symbol.code.startswith((*SH_MAIN, "688")):
        return Decimal("0.1")
    return Decimal(0)


def price_limits(symbol: StockSymbol, previous_close: Decimal) -> tuple[Decimal, Decimal]:
    """Return the lower and upper opening thresholds for a supported board."""
    number(previous_close, "previous close", Decimal("0.0001"), Decimal("1e12"))
    if symbol.market is Market.BJ and symbol.code.startswith("920"):
        rate = Decimal(".30")
    elif (symbol.market is Market.SH and symbol.code.startswith("688")) or (
        symbol.market is Market.SZ and symbol.code.startswith(("300", "301"))
    ):
        rate = Decimal(".20")
    elif (symbol.market is Market.SH and symbol.code.startswith(SH_MAIN)) or (
        symbol.market is Market.SZ and symbol.code.startswith(("000", "001", "002", "003"))
    ):
        rate = Decimal(".10")
    else:
        raise BacktestError(f"unsupported board for price limits: {symbol}")
    with localcontext(indicator_context()):
        return (
            (previous_close * (1 - rate)).quantize(CENT, rounding=ROUND_HALF_UP),
            (previous_close * (1 + rate)).quantize(CENT, rounding=ROUND_HALF_UP),
        )


@dataclass(frozen=True, slots=True)
class CorporateAction:
    ex_date: date
    split_ratio: Decimal
    cash_dividend_per_share: Decimal

    def __post_init__(self) -> None:
        if type(self.ex_date) is not date:
            raise BacktestError("ex_date must be an observation date")
        number(self.split_ratio, "split_ratio", high=Decimal("1e9"))
        if self.split_ratio == 0:
            raise BacktestError("split_ratio must be positive")
        number(self.cash_dividend_per_share, "cash_dividend_per_share")


@dataclass(frozen=True, slots=True)
class ActionPosting:
    action: CorporateAction
    shares_before: int
    shares_after: int
    cash_dividend: Decimal


def ex_reference_price(previous_close: Decimal, action: CorporateAction) -> Decimal:
    """Value one post-action share for the opening limits, before cent rounding."""
    with localcontext(indicator_context()):
        reference = (previous_close - action.cash_dividend_per_share) / action.split_ratio
        if reference < TICK:
            raise BacktestError(
                f"{action.ex_date} 除权参考价低于最小价位，请核对前收盘、红利与送转比例"
            )
        return reference


def post_entitlement(action: CorporateAction, shares: int, max_shares: int) -> ActionPosting:
    """Credit only overnight holders; fractional share settlement is unsupported."""
    with localcontext(indicator_context()) as ctx:
        ctx.prec = max(ctx.prec, len(action.split_ratio.as_tuple().digits) + len(str(shares)))
        adjusted = action.split_ratio * shares
        if adjusted != adjusted.to_integral_value() or adjusted > max_shares:
            raise BacktestError("corporate action requires a supported whole-share position")
    with localcontext(indicator_context()):
        dividend = money(shares * action.cash_dividend_per_share)
    return ActionPosting(action, shares, int(adjusted), dividend)
