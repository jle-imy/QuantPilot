"""Immutable indicator definitions, provenance and date-aligned output contracts."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from re import fullmatch
from typing import TypeAlias

from quantpilot.data.contracts import DailyBarsRequest, DailyBarsResult, DateRange, StockSymbol
from quantpilot.errors import DataValidationError, IndicatorValidationError
from quantpilot.indicators.precision import PRECISION_POLICY

CALCULATION_VERSION = "1"
INPUT_HASH_SCHEMA = "quantpilot.indicator-input.v1"
SeriesValues: TypeAlias = tuple[Decimal | None, ...]


class IndicatorName(StrEnum):
    MA = "ma"
    EMA = "ema"
    MACD = "macd"
    RSI = "rsi"


class PriceField(StrEnum):
    OPEN = "open"
    HIGH = "high"
    LOW = "low"
    CLOSE = "close"


class EMASeed(StrEnum):
    FIRST = "first"
    SMA = "sma"


def validate_period(value: int, name: str) -> None:
    """Reject implicit casts, booleans and nonpositive observation counts."""
    if type(value) is not int or value < 1:
        raise IndicatorValidationError(f"{name} must be a positive integer")


def validate_seed(seed: EMASeed) -> None:
    """Require an explicit supported initialization strategy."""
    if not isinstance(seed, EMASeed):
        raise IndicatorValidationError("seed must be EMASeed.FIRST or EMASeed.SMA")


@dataclass(frozen=True, slots=True)
class MAParameters:
    window: int = 5

    def __post_init__(self) -> None:
        validate_period(self.window, "window")


@dataclass(frozen=True, slots=True)
class EMAParameters:
    span: int = 12
    seed: EMASeed = EMASeed.FIRST

    def __post_init__(self) -> None:
        validate_period(self.span, "span")
        validate_seed(self.seed)


@dataclass(frozen=True, slots=True)
class MACDParameters:
    fast: int = 12
    slow: int = 26
    signal: int = 9
    seed: EMASeed = EMASeed.FIRST

    def __post_init__(self) -> None:
        for name in ("fast", "slow", "signal"):
            validate_period(getattr(self, name), name)
        if self.fast >= self.slow:
            raise IndicatorValidationError("MACD fast must be less than slow")
        validate_seed(self.seed)


@dataclass(frozen=True, slots=True)
class RSIParameters:
    period: int = 14

    def __post_init__(self) -> None:
        validate_period(self.period, "period")


Parameters: TypeAlias = MAParameters | EMAParameters | MACDParameters | RSIParameters


def _copy_parameters(value: Parameters) -> tuple[IndicatorName, Parameters]:
    if isinstance(value, MAParameters):
        return IndicatorName.MA, MAParameters(value.window)
    if isinstance(value, EMAParameters):
        return IndicatorName.EMA, EMAParameters(value.span, value.seed)
    if isinstance(value, MACDParameters):
        return IndicatorName.MACD, MACDParameters(value.fast, value.slow, value.signal, value.seed)
    if isinstance(value, RSIParameters):
        return IndicatorName.RSI, RSIParameters(value.period)
    raise IndicatorValidationError("parameters must use a supported immutable parameter model")


@dataclass(frozen=True, slots=True)
class IndicatorRequest:
    name: IndicatorName
    parameters: Parameters
    price_field: PriceField = PriceField.CLOSE
    calculation_version: str = CALCULATION_VERSION
    precision_policy: str = PRECISION_POLICY

    def __post_init__(self) -> None:
        if not isinstance(self.name, IndicatorName) or not isinstance(self.price_field, PriceField):
            raise IndicatorValidationError("indicator name and price field must use explicit enums")
        name, parameters = _copy_parameters(self.parameters)
        if name is not self.name:
            raise IndicatorValidationError("indicator name does not match its parameter model")
        object.__setattr__(self, "parameters", parameters)
        if self.name is IndicatorName.RSI and self.price_field is not PriceField.CLOSE:
            raise IndicatorValidationError("Wilder RSI version 1 uses close prices only")
        if (
            self.calculation_version != CALCULATION_VERSION
            or self.precision_policy != PRECISION_POLICY
        ):
            raise IndicatorValidationError("unsupported calculation version or precision policy")


def revalidate_request(request: IndicatorRequest) -> IndicatorRequest:
    """Copy and deeply validate even a frozen request altered by external code."""
    if not isinstance(request, IndicatorRequest):
        raise IndicatorValidationError("request must be an IndicatorRequest")
    return IndicatorRequest(
        request.name,
        request.parameters,
        request.price_field,
        request.calculation_version,
        request.precision_policy,
    )


def _digest(value: str, field: str) -> None:
    if not isinstance(value, str) or fullmatch(r"[0-9a-f]{64}", value) is None:
        raise IndicatorValidationError(f"{field} must be a lowercase SHA-256 digest")


@dataclass(frozen=True, slots=True)
class InputProvenance:
    """Caller-supplied source metadata; absence is explicit, not inferred or fabricated."""

    revision: str | None = None
    source_content_hash: str | None = None
    observed_at: datetime | None = None

    def __post_init__(self) -> None:
        if self.revision is not None and (
            not isinstance(self.revision, str)
            or not self.revision
            or len(self.revision) > 128
            or self.revision.strip() != self.revision
            or any(ord(char) < 32 for char in self.revision)
        ):
            raise IndicatorValidationError("revision must be a nonblank identifier or None")
        if self.source_content_hash is not None:
            _digest(self.source_content_hash, "source_content_hash")
        if self.observed_at is not None and (
            not isinstance(self.observed_at, datetime)
            or self.observed_at.utcoffset() != timedelta(0)
        ):
            raise IndicatorValidationError("observed_at must be an aware UTC datetime or None")


def revalidate_provenance(value: InputProvenance) -> InputProvenance:
    """Validate and copy externally supplied metadata without asserting authenticity."""
    if not isinstance(value, InputProvenance):
        raise IndicatorValidationError("provenance must be InputProvenance")
    return InputProvenance(value.revision, value.source_content_hash, value.observed_at)


@dataclass(frozen=True, slots=True)
class InputMetadata:
    data_request: DailyBarsRequest
    provider: str
    is_synthetic: bool
    adjustment_as_of: date | None
    input_hash: str
    provenance: InputProvenance = InputProvenance()
    input_hash_schema: str = INPUT_HASH_SCHEMA

    def __post_init__(self) -> None:
        try:
            request = self.data_request
            if (
                not isinstance(request, DailyBarsRequest)
                or not isinstance(request.symbol, StockSymbol)
                or not isinstance(request.date_range, DateRange)
            ):
                raise IndicatorValidationError("data_request contains invalid nested models")
            checked = DailyBarsRequest(
                StockSymbol(request.symbol.code, request.symbol.market),
                DateRange(request.date_range.start, request.date_range.end),
                request.adjustment,
            )
            DailyBarsResult(checked, (), self.provider, self.is_synthetic, self.adjustment_as_of)
        except DataValidationError as exc:
            raise IndicatorValidationError("invalid indicator input metadata") from exc
        object.__setattr__(self, "data_request", checked)
        object.__setattr__(self, "provenance", revalidate_provenance(self.provenance))
        _digest(self.input_hash, "input_hash")
        if self.input_hash_schema != INPUT_HASH_SCHEMA:
            raise IndicatorValidationError("unsupported input hash schema")


@dataclass(frozen=True, slots=True)
class IndicatorSeries:
    name: str
    values: SeriesValues

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name or not isinstance(self.values, tuple):
            raise IndicatorValidationError("series requires a name and immutable values tuple")
        started = False
        for value in self.values:
            if value is None:
                if started:
                    raise IndicatorValidationError("undefined values may only occur during warm-up")
            elif not isinstance(value, Decimal) or not value.is_finite():
                raise IndicatorValidationError("defined indicator values must be finite Decimals")
            else:
                started = True

    @property
    def warmup_count(self) -> int:
        """Number of actual leading undefined positions, bounded by the input length."""
        return next(
            (i for i, value in enumerate(self.values) if value is not None), len(self.values)
        )


def expected_series(request: IndicatorRequest) -> tuple[tuple[str, int], ...]:
    """Names and theoretical warm-up lengths fixed by the versioned definition."""
    parameters = revalidate_request(request).parameters
    if isinstance(parameters, MAParameters):
        return (("ma", parameters.window - 1),)
    if isinstance(parameters, EMAParameters):
        return (("ema", 0 if parameters.seed is EMASeed.FIRST else parameters.span - 1),)
    if isinstance(parameters, MACDParameters):
        first = parameters.seed is EMASeed.FIRST
        fast = 0 if first else parameters.fast - 1
        slow = 0 if first else parameters.slow - 1
        signal = 0 if first else slow + parameters.signal - 1
        return (
            ("fast_ema", fast),
            ("slow_ema", slow),
            ("dif", slow),
            ("signal", signal),
            ("histogram", signal),
        )
    return (("rsi", parameters.period),)


@dataclass(frozen=True, slots=True)
class IndicatorResult:
    request: IndicatorRequest
    input_metadata: InputMetadata
    dates: tuple[date, ...]
    series: tuple[IndicatorSeries, ...]

    def __post_init__(self) -> None:
        request = revalidate_request(self.request)
        object.__setattr__(self, "request", request)
        metadata = self.input_metadata
        if not isinstance(metadata, InputMetadata):
            raise IndicatorValidationError("input_metadata must be InputMetadata")
        checked = InputMetadata(
            metadata.data_request,
            metadata.provider,
            metadata.is_synthetic,
            metadata.adjustment_as_of,
            metadata.input_hash,
            metadata.provenance,
            metadata.input_hash_schema,
        )
        object.__setattr__(self, "input_metadata", checked)
        if not isinstance(self.dates, tuple) or not isinstance(self.series, tuple):
            raise IndicatorValidationError("dates and series must be immutable tuples")
        previous: date | None = None
        for day in self.dates:
            if type(day) is not date or (previous is not None and day <= previous):
                raise IndicatorValidationError("indicator dates must be unique and ascending dates")
            if (
                not checked.data_request.date_range.start
                <= day
                <= checked.data_request.date_range.end
            ):
                raise IndicatorValidationError("indicator date is outside the input request")
            previous = day
        definitions = expected_series(request)
        if len(self.series) != len(definitions):
            raise IndicatorValidationError("unexpected number of indicator components")
        copied: list[IndicatorSeries] = []
        for series, (name, warmup) in zip(self.series, definitions, strict=True):
            if not isinstance(series, IndicatorSeries):
                raise IndicatorValidationError("series must contain IndicatorSeries models")
            value = IndicatorSeries(series.name, series.values)
            if value.name != name or len(value.values) != len(self.dates):
                raise IndicatorValidationError("component names, lengths and dates must align")
            if value.warmup_count != min(warmup, len(self.dates)):
                raise IndicatorValidationError(
                    "undefined positions do not match the indicator definition"
                )
            for number in value.values:
                if number is None:
                    continue
                if name in ("ma", "ema", "fast_ema", "slow_ema") and number <= 0:
                    raise IndicatorValidationError("price averages must remain positive")
                if name == "rsi" and not Decimal(0) <= number <= Decimal(100):
                    raise IndicatorValidationError("RSI must be in the inclusive interval [0, 100]")
            copied.append(value)
        object.__setattr__(self, "series", tuple(copied))
