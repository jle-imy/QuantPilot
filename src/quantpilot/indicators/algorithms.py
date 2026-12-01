"""Causal observation-based indicators under the fixed Decimal policy."""

from datetime import date
from decimal import Decimal, DecimalException, InvalidOperation, localcontext

from quantpilot.data.contracts import OHLCVBar, StockSymbol
from quantpilot.errors import (
    DataValidationError,
    IndicatorCalculationError,
    IndicatorValidationError,
)
from quantpilot.indicators.contracts import (
    EMASeed,
    SeriesValues,
    validate_period,
    validate_seed,
)
from quantpilot.indicators.precision import indicator_context


def _validate_prices(prices: tuple[Decimal, ...]) -> None:
    if not isinstance(prices, tuple):
        raise IndicatorValidationError("prices must be an immutable tuple")
    for price in prices:
        if not isinstance(price, Decimal) or not price.is_finite() or price <= 0:
            raise IndicatorValidationError("prices must contain finite positive Decimals")


def _validate_bars(bars: tuple[OHLCVBar, ...]) -> None:
    if not isinstance(bars, tuple):
        raise IndicatorValidationError("bars must be an immutable tuple")
    previous_day: date | None = None
    symbol: StockSymbol | None = None
    for bar in bars:
        if not isinstance(bar, OHLCVBar) or not isinstance(bar.symbol, StockSymbol):
            raise IndicatorValidationError("bars must contain only OHLCVBar observations")
        try:
            OHLCVBar(
                StockSymbol(bar.symbol.code, bar.symbol.market),
                bar.trade_date,
                bar.open,
                bar.high,
                bar.low,
                bar.close,
                bar.volume,
                bar.amount,
            )
        except DataValidationError as exc:
            raise IndicatorValidationError("indicator bar violates the OHLCV contract") from exc
        if symbol is not None and bar.symbol != symbol:
            raise IndicatorValidationError("bars must belong to one security")
        if previous_day is not None and bar.trade_date <= previous_day:
            raise IndicatorValidationError("bar dates must be strictly increasing")
        symbol = bar.symbol
        previous_day = bar.trade_date


def _checked(value: Decimal, *, positive: bool = False, rsi_value: bool = False) -> Decimal:
    if (
        not value.is_finite()
        or (positive and value <= 0)
        or (rsi_value and not Decimal(0) <= value <= Decimal(100))
    ):
        raise InvalidOperation("indicator result is outside its supported range")
    return value


def _rounded(prices: tuple[Decimal, ...]) -> tuple[Decimal, ...]:
    return tuple(_checked(+price, positive=True) for price in prices)


def _mean(values: tuple[Decimal, ...]) -> Decimal:
    return sum(values, Decimal(0)) / Decimal(len(values))


def _ema(values: tuple[Decimal, ...], span: int, seed: EMASeed) -> SeriesValues:
    if not values:
        return ()
    if span == 1:
        # Alpha is exactly one: avoid cancellation in old + (new - old).
        return values
    if seed is EMASeed.SMA and len(values) < span:
        return (None,) * len(values)
    alpha = Decimal(2) / Decimal(span + 1)
    if seed is EMASeed.FIRST:
        previous = values[0]
        output: list[Decimal | None] = [previous]
        start = 1
    else:
        previous = _checked(sum(values[:span], Decimal(0)) / Decimal(span))
        output = [None] * (span - 1) + [previous]
        start = span
    for value in values[start:]:
        previous = _checked(previous + alpha * (value - previous))
        output.append(previous)
    return tuple(output)


def ma(prices: tuple[Decimal, ...], window: int = 5) -> SeriesValues:
    """Return independent chronological window means with leading undefined values."""
    _validate_prices(prices)
    validate_period(window, "window")
    try:
        with localcontext(indicator_context()):
            values = _rounded(prices)
            output: list[Decimal | None] = []
            for index in range(len(values)):
                if index < window - 1:
                    output.append(None)
                else:
                    output.append(
                        _checked(_mean(values[index - window + 1 : index + 1]), positive=True)
                    )
            return tuple(output)
    except DecimalException as exc:
        raise IndicatorCalculationError("MA exceeds the fixed Decimal calculation policy") from exc


def ema(prices: tuple[Decimal, ...], span: int = 12, seed: EMASeed = EMASeed.FIRST) -> SeriesValues:
    """Return an EMA initialized by the first observation or a complete SMA seed."""
    _validate_prices(prices)
    validate_period(span, "span")
    validate_seed(seed)
    try:
        with localcontext(indicator_context()):
            output = _ema(_rounded(prices), span, seed)
            for value in output:
                if value is not None:
                    _checked(value, positive=True)
            return output
    except DecimalException as exc:
        raise IndicatorCalculationError("EMA exceeds the fixed Decimal calculation policy") from exc


def macd(
    prices: tuple[Decimal, ...],
    fast: int = 12,
    slow: int = 26,
    signal: int = 9,
    seed: EMASeed = EMASeed.FIRST,
) -> tuple[SeriesValues, SeriesValues, SeriesValues, SeriesValues, SeriesValues]:
    """Return fast EMA, slow EMA, DIF, signal and unscaled histogram, date aligned."""
    _validate_prices(prices)
    validate_period(fast, "fast")
    validate_period(slow, "slow")
    validate_period(signal, "signal")
    validate_seed(seed)
    if fast >= slow:
        raise IndicatorValidationError("MACD fast must be less than slow")
    try:
        with localcontext(indicator_context()):
            values = _rounded(prices)
            fast_values = _ema(values, fast, seed)
            slow_values = _ema(values, slow, seed)
            differences: list[Decimal | None] = []
            defined: list[Decimal] = []
            for fast_value, slow_value in zip(fast_values, slow_values, strict=True):
                if fast_value is not None:
                    _checked(fast_value, positive=True)
                if slow_value is not None:
                    _checked(slow_value, positive=True)
                if fast_value is None or slow_value is None:
                    differences.append(None)
                else:
                    difference = _checked(fast_value - slow_value)
                    differences.append(difference)
                    defined.append(difference)
            leading = len(values) - len(defined)
            signals = (None,) * leading + _ema(tuple(defined), signal, seed)
            histogram = tuple(
                None if difference is None or line is None else _checked(difference - line)
                for difference, line in zip(differences, signals, strict=True)
            )
            return fast_values, slow_values, tuple(differences), signals, histogram
    except DecimalException as exc:
        raise IndicatorCalculationError(
            "MACD exceeds the fixed Decimal calculation policy"
        ) from exc


def _rsi_value(gain: Decimal, loss: Decimal) -> Decimal:
    if gain == 0 and loss == 0:
        return Decimal(50)
    if loss == 0:
        return Decimal(100)
    if gain == 0:
        return Decimal(0)
    return _checked(Decimal(100) * (gain / (gain + loss)), rsi_value=True)


def rsi(prices: tuple[Decimal, ...], period: int = 14) -> SeriesValues:
    """Return Wilder RSI after a complete seed of period adjacent price changes."""
    _validate_prices(prices)
    validate_period(period, "period")
    try:
        with localcontext(indicator_context()):
            values = _rounded(prices)
            if len(values) <= period:
                return (None,) * len(values)
            output: list[Decimal | None] = [None] * min(period, len(values))
            gain = Decimal(0)
            loss = Decimal(0)
            divisor = Decimal(period)
            for index in range(1, len(values)):
                delta = _checked(values[index] - values[index - 1])
                current_gain = max(delta, Decimal(0))
                current_loss = max(-delta, Decimal(0))
                if index <= period:
                    gain += current_gain
                    loss += current_loss
                    if index == period:
                        gain /= divisor
                        loss /= divisor
                        output.append(_rsi_value(gain, loss))
                else:
                    gain = (gain * Decimal(period - 1) + current_gain) / divisor
                    loss = (loss * Decimal(period - 1) + current_loss) / divisor
                    output.append(_rsi_value(gain, loss))
            return tuple(output)
    except DecimalException as exc:
        raise IndicatorCalculationError("RSI exceeds the fixed Decimal calculation policy") from exc


def _population_std(values: tuple[Decimal, ...]) -> Decimal:
    # Translating the window keeps dispersion zero for equal prices even if the MA rounded.
    offsets = tuple(value - values[0] for value in values)
    mean_offset = _mean(offsets)
    return _mean(tuple((offset - mean_offset) ** 2 for offset in offsets)).sqrt()


def bollinger_bands(
    prices: tuple[Decimal, ...], window: int = 20, num_std: Decimal = Decimal(2)
) -> tuple[SeriesValues, SeriesValues, SeriesValues]:
    """Return the window MA, upper band and lower band using population deviation."""
    _validate_prices(prices)
    validate_period(window, "window")
    if not isinstance(num_std, Decimal) or not num_std.is_finite() or num_std < 0:
        raise IndicatorValidationError("num_std must be a finite nonnegative Decimal")
    try:
        with localcontext(indicator_context()):
            values = _rounded(prices)
            multiplier = +num_std
            leading = min(window - 1, len(values))
            middle: list[Decimal | None] = [None] * leading
            upper: list[Decimal | None] = [None] * leading
            lower: list[Decimal | None] = [None] * leading
            for end in range(window, len(values) + 1):
                sample = values[end - window : end]
                center = _checked(_mean(sample), positive=True)
                width = multiplier * _population_std(sample) if multiplier else Decimal(0)
                middle.append(center)
                upper.append(_checked(center + width))
                lower.append(_checked(center - width))
            return tuple(middle), tuple(upper), tuple(lower)
    except DecimalException as exc:
        raise IndicatorCalculationError(
            "Bollinger Bands exceed the fixed Decimal calculation policy"
        ) from exc


def atr(bars: tuple[OHLCVBar, ...], period: int = 14) -> SeriesValues:
    """Return Wilder ATR seeded from the first period true ranges with a previous close."""
    _validate_bars(bars)
    validate_period(period, "period")
    try:
        with localcontext(indicator_context()):
            highs = _rounded(tuple(bar.high for bar in bars))
            lows = _rounded(tuple(bar.low for bar in bars))
            closes = _rounded(tuple(bar.close for bar in bars))
            if len(bars) <= period:
                return (None,) * len(bars)
            true_ranges = tuple(
                max(high - low, abs(high - previous_close), abs(low - previous_close))
                for high, low, previous_close in zip(highs[1:], lows[1:], closes[:-1], strict=True)
            )
            average = _checked(_mean(true_ranges[:period]))
            output: list[Decimal | None] = [None] * period + [average]
            weight = Decimal(period - 1)
            divisor = Decimal(period)
            for true_range in true_ranges[period:]:
                average = _checked((weight * average + true_range) / divisor)
                output.append(average)
            return tuple(output)
    except DecimalException as exc:
        raise IndicatorCalculationError("ATR exceeds the fixed Decimal calculation policy") from exc


def roc(prices: tuple[Decimal, ...], period: int = 20) -> SeriesValues:
    """Return fractional price change relative to the price period observations ago."""
    _validate_prices(prices)
    validate_period(period, "period")
    try:
        with localcontext(indicator_context()):
            values = _rounded(prices)
            leading = min(period, len(values))
            return (None,) * leading + tuple(
                _checked((current - previous) / previous)
                for previous, current in zip(
                    values[: len(values) - leading], values[leading:], strict=True
                )
            )
    except DecimalException as exc:
        raise IndicatorCalculationError("ROC exceeds the fixed Decimal calculation policy") from exc


def donchian_channel(
    bars: tuple[OHLCVBar, ...], window: int = 20
) -> tuple[SeriesValues, SeriesValues]:
    """Return the highest high and lowest low of the completed bars before each index."""
    _validate_bars(bars)
    validate_period(window, "window")
    try:
        with localcontext(indicator_context()):
            highs = _rounded(tuple(bar.high for bar in bars))
            lows = _rounded(tuple(bar.low for bar in bars))
            leading = (None,) * min(window, len(bars))
            indices = range(window, len(bars))
            return (
                leading + tuple(max(highs[index - window : index]) for index in indices),
                leading + tuple(min(lows[index - window : index]) for index in indices),
            )
    except DecimalException as exc:
        raise IndicatorCalculationError(
            "Donchian Channel exceeds the fixed Decimal calculation policy"
        ) from exc
