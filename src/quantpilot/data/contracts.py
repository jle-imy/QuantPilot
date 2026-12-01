"""Data models for daily A-share bars and the provider boundary."""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from re import fullmatch
from typing import Protocol, Self

from quantpilot.errors import DataValidationError


class Market(StrEnum):
    SH = "SH"
    SZ = "SZ"
    BJ = "BJ"


@dataclass(frozen=True, slots=True)
class StockSymbol:
    code: str
    market: Market

    def __post_init__(self) -> None:
        if not isinstance(self.code, str) or fullmatch(r"[0-9]{6}", self.code) is None:
            raise DataValidationError("stock code must contain exactly six ASCII digits")
        if not isinstance(self.market, Market):
            raise DataValidationError("stock market must be explicitly specified as SH, SZ, or BJ")

    @classmethod
    def parse(cls, value: str) -> Self:
        """Parse the canonical CODE.MARKET form without inferring a market."""
        if not isinstance(value, str):
            raise DataValidationError("stock symbol must be a string in CODE.MARKET form")
        match = fullmatch(r"([0-9]{6})\.(SH|SZ|BJ)", value)
        if match is None:
            raise DataValidationError("stock symbol must use CODE.MARKET form, e.g. 600000.SH")
        return cls(match[1], Market(match[2]))

    def __str__(self) -> str:
        return f"{self.code}.{self.market.value}"


class Adjustment(StrEnum):
    NONE = "none"
    QFQ = "qfq"
    HFQ = "hfq"


def _validate_date(value: date, field: str) -> None:
    if not isinstance(value, date) or isinstance(value, datetime):
        raise DataValidationError(f"{field} must be a date without a time")


@dataclass(frozen=True, slots=True)
class DateRange:
    """A closed range of exchange-local calendar dates."""

    start: date
    end: date

    def __post_init__(self) -> None:
        _validate_date(self.start, "start")
        _validate_date(self.end, "end")
        if self.start > self.end:
            raise DataValidationError("date range start must not be after end")


@dataclass(frozen=True, slots=True)
class OHLCVBar:
    """One daily bar; prices are CNY/share, volume shares, and amount CNY."""

    symbol: StockSymbol
    trade_date: date
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: int
    amount: Decimal | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.symbol, StockSymbol):
            raise DataValidationError("bar symbol must be a StockSymbol")
        _validate_date(self.trade_date, "trade_date")
        for field, price in (
            ("open", self.open),
            ("high", self.high),
            ("low", self.low),
            ("close", self.close),
        ):
            if not isinstance(price, Decimal) or not price.is_finite() or price <= 0:
                raise DataValidationError(f"{field} must be a finite, positive Decimal")
        if not (self.low <= self.open <= self.high and self.low <= self.close <= self.high):
            raise DataValidationError("low and high must bound both open and close")
        if isinstance(self.volume, bool) or not isinstance(self.volume, int) or self.volume < 0:
            raise DataValidationError("volume must be a nonnegative integer number of shares")
        if self.amount is not None and (
            not isinstance(self.amount, Decimal) or not self.amount.is_finite() or self.amount < 0
        ):
            raise DataValidationError("amount must be a finite, nonnegative Decimal or None")


@dataclass(frozen=True, slots=True)
class DailyBarsRequest:
    symbol: StockSymbol
    date_range: DateRange
    adjustment: Adjustment = Adjustment.NONE

    def __post_init__(self) -> None:
        if not isinstance(self.symbol, StockSymbol):
            raise DataValidationError("request symbol must be a StockSymbol")
        if not isinstance(self.date_range, DateRange):
            raise DataValidationError("request date range must be a DateRange")
        if not isinstance(self.adjustment, Adjustment):
            raise DataValidationError("request adjustment must be an Adjustment")


@dataclass(frozen=True, slots=True)
class DailyBarsResult:
    """Validated provider data, including its source and adjustment snapshot."""

    request: DailyBarsRequest
    bars: tuple[OHLCVBar, ...]
    provider: str
    is_synthetic: bool = False
    adjustment_as_of: date | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.request, DailyBarsRequest):
            raise DataValidationError("result request must be a DailyBarsRequest")
        if not isinstance(self.provider, str) or not self.provider.strip():
            raise DataValidationError("result provider must be a nonblank identifier")
        if not isinstance(self.is_synthetic, bool):
            raise DataValidationError("is_synthetic must be a bool")
        if self.request.adjustment is Adjustment.NONE:
            if self.adjustment_as_of is not None:
                raise DataValidationError("unadjusted results must omit adjustment_as_of")
        elif self.adjustment_as_of is None:
            raise DataValidationError("adjusted results require adjustment_as_of")
        else:
            _validate_date(self.adjustment_as_of, "adjustment_as_of")

        if not isinstance(self.bars, tuple):
            raise DataValidationError("result bars must be a tuple")
        start, end = self.request.date_range.start, self.request.date_range.end
        previous: date | None = None
        for bar in self.bars:
            if not isinstance(bar, OHLCVBar):
                raise DataValidationError("result bars must contain only OHLCVBar values")
            if bar.symbol != self.request.symbol:
                raise DataValidationError("bar symbol does not match request symbol")
            if not start <= bar.trade_date <= end:
                raise DataValidationError("bar date is outside the requested range")
            if previous is not None and bar.trade_date <= previous:
                raise DataValidationError("bar dates must be unique and in ascending order")
            previous = bar.trade_date


class DailyBarsProvider(Protocol):
    def fetch_daily(self, request: DailyBarsRequest) -> DailyBarsResult:
        """Fetch daily bars, raising a data error if the request cannot be fulfilled."""
        ...
