"""Offline unit checks of the frozen indicator formulas and arithmetic boundary."""

from collections.abc import Callable
from decimal import ROUND_DOWN, Decimal, DecimalException, Inexact, localcontext
from typing import Any

import pytest

from quantpilot.errors import IndicatorCalculationError, IndicatorValidationError
from quantpilot.indicators.algorithms import ema, ma, macd, rsi
from quantpilot.indicators.contracts import EMASeed


def prices(*values: str) -> tuple[Decimal, ...]:
    return tuple(Decimal(value) for value in values)


def test_empty_single_and_short_inputs() -> None:
    assert ma(()) == ema(()) == rsi(()) == ()
    assert macd(()) == ((), (), (), (), ())
    assert ma(prices("3")) == (None,)
    assert ema(prices("3")) == prices("3")
    assert ema(prices("3"), 2, EMASeed.SMA) == (None,)
    assert rsi(prices("3")) == (None,)
    assert ma(prices("3"), 1) == prices("3")


def test_ma_independent_windows_and_input_rounding() -> None:
    assert ma(prices("1", "2", "3", "4"), 2) == (None, *prices("1.5", "2.5", "3.5"))
    assert ma(prices("1E100", "1", "1", "1"), 2)[2:] == prices("1", "1")
    rounded = Decimal("1.123456789012345678901234567890124")
    assert ma(prices("1.1234567890123456789012345678901235"), 1) == (rounded,)
    assert ema(prices("1.1234567890123456789012345678901235")) == (rounded,)


def test_ema_seeds_and_fixed_recurrence() -> None:
    values = prices("1", "3", "5", "7")
    assert ema(values, 3) == prices("1", "2", "3.5", "5.25")
    assert ema(values, 3, EMASeed.SMA) == (None, None, *prices("3", "5"))
    assert ema(values, 1) == values
    assert ema(values, 1, EMASeed.SMA) == values


@pytest.mark.parametrize("seed", list(EMASeed))
def test_span_one_is_identity_even_across_large_scale_changes(seed: EMASeed) -> None:
    values = prices("1E100", "1", "1E-100", "3")
    assert ema(values, 1, seed) == values


@pytest.mark.parametrize("seed", list(EMASeed))
def test_constant_macd_is_defined_zero_after_warmup(seed: EMASeed) -> None:
    output = macd(prices(*(["7"] * 8)), 2, 4, 3, seed)
    warmups = (0, 0, 0, 0, 0) if seed is EMASeed.FIRST else (1, 3, 3, 5, 5)
    for index, (series, warmup) in enumerate(zip(output, warmups, strict=True)):
        assert series[:warmup] == (None,) * warmup
        assert series[warmup:] == (Decimal(7 if index < 2 else 0),) * (8 - warmup)


def test_macd_negative_dif_and_unscaled_histogram() -> None:
    output = macd(prices("8", "4", "2"), 1, 3, 3)
    assert output[0] == prices("8", "4", "2")
    assert output[1] == prices("8", "6", "4")
    assert output[2] == prices("0", "-2", "-2")
    assert output[3] == prices("0", "-1", "-1.5")
    assert output[4] == prices("0", "-1", "-0.5")


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        (prices("1", "2", "3", "4"), "100"),
        (prices("4", "3", "2", "1"), "0"),
        (prices("2", "2", "2", "2"), "50"),
    ],
)
def test_rsi_trend_and_flat(values: tuple[Decimal, ...], expected: str) -> None:
    assert rsi(values, 2) == (None, None, Decimal(expected), Decimal(expected))


def test_rsi_wilder_and_period_one() -> None:
    assert rsi(prices("1", "3", "1", "3"), 2) == (None, None, *prices("50", "75"))
    assert rsi(prices("1", "3", "1", "1"), 1) == (None, *prices("100", "0", "50"))


@pytest.mark.parametrize("algorithm", [ma, ema, macd, rsi])
@pytest.mark.parametrize(
    "invalid",
    [
        [],
        [Decimal(1)],
        (1,),
        (1.5,),
        ("1",),
        (True,),
        (None,),
        prices("0"),
        prices("-1"),
        prices("NaN"),
        prices("sNaN"),
        prices("Infinity"),
    ],
)
def test_reject_invalid_prices(algorithm: Callable[..., Any], invalid: Any) -> None:
    with pytest.raises(IndicatorValidationError):
        algorithm(invalid)


@pytest.mark.parametrize("bad", [0, -1, True, False, 1.5, "2", None])
@pytest.mark.parametrize(
    ("algorithm", "parameter"),
    [
        (ma, "window"),
        (ema, "span"),
        (macd, "fast"),
        (macd, "slow"),
        (macd, "signal"),
        (rsi, "period"),
    ],
)
def test_reject_invalid_period(algorithm: Callable[..., Any], parameter: str, bad: Any) -> None:
    with pytest.raises(IndicatorValidationError):
        algorithm((), **{parameter: bad})


@pytest.mark.parametrize("bad", ["first", "sma", None, True])
@pytest.mark.parametrize("algorithm", [ema, macd])
def test_reject_implicit_seed(algorithm: Callable[..., Any], bad: Any) -> None:
    with pytest.raises(IndicatorValidationError):
        algorithm((), seed=bad)


@pytest.mark.parametrize(("fast", "slow"), [(2, 2), (3, 2)])
def test_reject_nonascending_macd_spans(fast: int, slow: int) -> None:
    with pytest.raises(IndicatorValidationError):
        macd((), fast, slow)


@pytest.mark.parametrize("algorithm", [ma, ema, macd, rsi])
@pytest.mark.parametrize("value", ["1E1000000", "1E-1000033"])
def test_numeric_range_error_retains_decimal_cause(
    algorithm: Callable[..., Any], value: str
) -> None:
    with pytest.raises(IndicatorCalculationError) as caught:
        algorithm(prices(value))
    assert isinstance(caught.value.__cause__, DecimalException)


def test_intermediate_overflow_is_explicit() -> None:
    with pytest.raises(IndicatorCalculationError) as caught:
        ma(prices("9E999999", "9E999999"), 2)
    assert isinstance(caught.value.__cause__, DecimalException)
    # The stable ratio is representable here; only an actual seed-sum overflow fails.
    assert rsi(prices("1", "9E999999", "1"), 2) == (None, None, Decimal(50))
    with pytest.raises(IndicatorCalculationError):
        rsi(prices("1", "9E999999", "1", "9E999999"), 3)


def test_short_rsi_does_not_compute_an_unavailable_seed() -> None:
    assert rsi(prices("1", "9E999999", "1", "9E999999"), 14) == (None,) * 4


@pytest.mark.parametrize("algorithm", [ma, ema, macd, rsi])
def test_ambient_context_is_ignored_and_unchanged(algorithm: Callable[..., Any]) -> None:
    values = prices("1.234567890123456789", "2", "1.5", "4", "3", "2", "8")
    baseline = algorithm(values)
    with localcontext() as context:
        context.prec = 3
        context.rounding = ROUND_DOWN
        context.Emax = 3
        context.Emin = -3
        context.traps[Inexact] = True
        context.flags[Inexact] = True
        original = context.copy()
        assert algorithm(values) == baseline
        assert context.prec == original.prec
        assert context.rounding == original.rounding
        assert context.Emax == original.Emax and context.Emin == original.Emin
        assert context.traps == original.traps and context.flags == original.flags


def test_every_prefix_and_future_change_preserve_existing_outputs() -> None:
    values = prices("1", "4", "2", "8", "3", "9", "7", "5", "1E100")
    functions: list[Callable[[tuple[Decimal, ...]], Any]] = [
        lambda data: ma(data, 3),
        lambda data: ema(data, 3),
        lambda data: ema(data, 3, EMASeed.SMA),
        lambda data: rsi(data, 3),
    ]
    for function in functions:
        output = function(values)
        for length in range(len(values) + 1):
            assert function(values[:length]) == output[:length]
        assert function(values[:-1] + prices("0.01"))[:-1] == output[:-1]
    for seed in EMASeed:
        output = macd(values, 2, 4, 3, seed)
        for length in range(len(values) + 1):
            prefix = macd(values[:length], 2, 4, 3, seed)
            assert prefix == tuple(series[:length] for series in output)
