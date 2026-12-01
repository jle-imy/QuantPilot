"""Independent numerical and contract checks for the four P1-A indicators."""

from dataclasses import FrozenInstanceError, replace
from datetime import date, timedelta
from decimal import ROUND_DOWN, Decimal, Inexact, Overflow, Rounded, localcontext
from fractions import Fraction

import pytest

from quantpilot.data.contracts import OHLCVBar, StockSymbol
from quantpilot.errors import IndicatorCalculationError, IndicatorValidationError
from quantpilot.indicators import atr, bollinger_bands, donchian_channel, roc
from quantpilot.indicators.algorithms import ma
from quantpilot.indicators.contracts import SeriesValues

_SYMBOL = StockSymbol.parse("600000.SH")
_START = date(2025, 1, 2)
_QUOTES = (
    (10, 13, 9, 12),
    (20, 22, 19, 21),
    (8, 9, 7, 8),
    (8, 11, 7, 9),
    (9, 9, 9, 9),
    (10, 12, 9, 11),
    (12, 14, 10, 10),
)


def _bars(quotes: tuple[tuple[int, int, int, int], ...] = _QUOTES) -> tuple[OHLCVBar, ...]:
    return tuple(
        OHLCVBar(_SYMBOL, _START + timedelta(days=3 * index), *map(Decimal, quote), 0)
        for index, quote in enumerate(quotes)
    )


def _decimal(value: Fraction) -> Decimal:
    return Decimal(value.numerator) / Decimal(value.denominator)


def _compare(actual: SeriesValues, expected: SeriesValues) -> None:
    with localcontext(prec=70):
        for observed, reference in zip(actual, expected, strict=True):
            if reference is None:
                assert observed is None
            else:
                assert isinstance(observed, Decimal)
                assert abs(observed - reference) <= Decimal("1e-29") * max(abs(reference), 1)


def test_bollinger_bands_match_exact_moments_and_decimal_square_root() -> None:
    readings = (3, 12, 8, 4, 4, 4, 9)
    prices = tuple(map(Decimal, readings))
    multiplier = Decimal("2.5")
    actual = bollinger_bands(prices, window=3, num_std=multiplier)
    reference: list[list[Decimal | None]] = [[None, None] for _ in range(3)]
    with localcontext(prec=70):
        for end in range(3, len(readings) + 1):
            first, second, third = readings[end - 3 : end]
            center = Fraction(first + second + third, 3)
            square_moment = Fraction(first**2 + second**2 + third**2, 3)
            deviation = _decimal(square_moment - center**2).sqrt()
            middle = _decimal(center)
            for component, value in zip(
                reference,
                (middle, middle + multiplier * deviation, middle - multiplier * deviation),
                strict=True,
            ):
                component.append(value)
    for component, expected in zip(actual, reference, strict=True):
        _compare(component, tuple(expected))
    assert actual[0] == ma(prices, 3)
    assert actual[2][2] < 0
    assert tuple(component[5] for component in actual) == (Decimal(4),) * 3


def test_atr_matches_fractional_closed_form_across_true_price_gaps() -> None:
    # Include the previous close in each bar's range. Then use the closed-form Wilder weights.
    spans = (10, 14, 4, 0, 3, 4)
    for period in (1, 2, 4):
        with localcontext(prec=70):
            initial = Fraction(sum(spans[:period]), period)
            decay = Fraction(period - 1, period)
            expected = (None,) * period + tuple(
                _decimal(
                    initial * decay ** (index - period)
                    + sum(
                        Fraction(spans[j], period) * decay ** (index - j - 1)
                        for j in range(period, index)
                    )
                )
                for index in range(period, len(spans) + 1)
            )
        _compare(atr(_bars(), period), expected)


def test_roc_matches_return_ratios_with_leading_undefined_positions() -> None:
    values = (12, 21, 8, 9, 9, 11, 10)
    prices = tuple(map(Decimal, values))
    for period in (1, 3, 6):
        with localcontext(prec=70):
            expected = (None,) * period + tuple(
                _decimal(Fraction(values[i], values[i - period]) - 1)
                for i in range(period, len(values))
            )
        _compare(roc(prices, period), expected)


def test_donchian_excludes_current_bar_and_respects_price_gaps() -> None:
    bars = _bars()
    top, bottom = donchian_channel(bars, window=2)
    assert top == (None, None, *map(Decimal, (22, 22, 11, 11, 12)))
    assert bottom == (None, None, *map(Decimal, (9, 7, 7, 7, 9)))
    changed = (*bars[:-1], replace(bars[-1], high=Decimal(90), low=Decimal(1)))
    assert donchian_channel(changed, window=2) == (top, bottom)


def _components(bars: tuple[OHLCVBar, ...]) -> tuple[SeriesValues, ...]:
    prices = tuple(bar.close for bar in bars)
    return (
        *bollinger_bands(prices, 3),
        atr(bars, 3),
        roc(prices, 3),
        *donchian_channel(bars, 3),
    )


def test_every_prefix_is_invariant_and_context_is_untouched() -> None:
    bars = _bars()
    complete = _components(bars)
    with localcontext(prec=5, rounding=ROUND_DOWN, Emin=-12, Emax=12) as ambient:
        ambient.traps[Inexact] = True
        ambient.flags[Rounded] = True
        before_flags = ambient.flags.copy()
        before_traps = ambient.traps.copy()
        assert _components(bars) == complete
        for length in range(len(bars) + 1):
            assert _components(bars[:length]) == tuple(series[:length] for series in complete)
        changed = (*bars[:-1], replace(bars[-1], high=Decimal("1e20"), close=Decimal("1e20")))
        assert tuple(series[:-1] for series in _components(changed)) == tuple(
            series[:-1] for series in complete
        )
        assert ambient.flags.copy() == before_flags
        assert ambient.traps.copy() == before_traps
        assert (ambient.prec, ambient.rounding, ambient.Emin, ambient.Emax) == (
            5,
            ROUND_DOWN,
            -12,
            12,
        )


def test_defaults_and_degenerate_constant_series_preserve_zero_and_warmup() -> None:
    bars = _bars(((9, 9, 9, 9),) * 21)
    prices = tuple(bar.close for bar in bars)
    assert bollinger_bands(prices) == ((None,) * 19 + (Decimal(9),) * 2,) * 3
    assert atr(bars) == (None,) * 14 + (Decimal(0),) * 7
    assert roc(prices) == (None,) * 20 + (Decimal(0),)
    assert donchian_channel(bars) == ((None,) * 20 + (Decimal(9),),) * 2
    assert bollinger_bands(prices, window=1) == (prices,) * 3
    assert (
        bollinger_bands((Decimal(1), Decimal(8)), window=2, num_std=Decimal(0))
        == ((None, Decimal("4.5")),) * 3
    )
    for component in _components(bars[:2]):
        assert component == (None, None)
    with pytest.raises(FrozenInstanceError):
        bars[0].close = Decimal(8)


def test_invalid_numeric_and_bar_inputs_fail_at_the_boundary() -> None:
    bars = _bars()
    prices = tuple(bar.close for bar in bars)
    for prices_input in ([Decimal(1)], (Decimal(0),), (Decimal("sNaN"),), (1,)):
        with pytest.raises(IndicatorValidationError):
            bollinger_bands(prices_input)
        with pytest.raises(IndicatorValidationError):
            roc(prices_input)
    for invalid in (Decimal("NaN"), Decimal(-1), 2):
        with pytest.raises(IndicatorValidationError, match="num_std"):
            bollinger_bands(prices, num_std=invalid)
    for period in (0, -1, True, Decimal(3)):
        with pytest.raises(IndicatorValidationError, match="window"):
            bollinger_bands(prices, period)
        with pytest.raises(IndicatorValidationError, match="period"):
            roc(prices, period)
        with pytest.raises(IndicatorValidationError, match="period"):
            atr(bars, period)
        with pytest.raises(IndicatorValidationError, match="window"):
            donchian_channel(bars, period)

    other_symbol = replace(bars[1], symbol=StockSymbol.parse("000001.SZ"))
    malformed = replace(bars[1])
    object.__setattr__(malformed, "high", Decimal("NaN"))
    for invalid_bars in (
        [bars[0]],
        (None,),
        bars[::-1],
        (bars[0], bars[0]),
        (bars[0], other_symbol),
        (bars[0], malformed),
    ):
        with pytest.raises(IndicatorValidationError):
            atr(invalid_bars)
        with pytest.raises(IndicatorValidationError):
            donchian_channel(invalid_bars)


def test_decimal_overflow_is_reported_with_a_cause() -> None:
    with pytest.raises(IndicatorCalculationError) as error:
        bollinger_bands((Decimal(1), Decimal("1e600000")), window=2)
    assert isinstance(error.value.__cause__, Overflow)
