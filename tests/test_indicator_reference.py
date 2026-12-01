"""Independent rational oracles; no production algorithm is used to build expected values."""

from dataclasses import replace
from datetime import date, timedelta
from decimal import ROUND_DOWN, Decimal, Inexact, localcontext
from fractions import Fraction

import pytest

from quantpilot.data.contracts import (
    Adjustment,
    DailyBarsRequest,
    DailyBarsResult,
    DateRange,
    Market,
    OHLCVBar,
    StockSymbol,
)
from quantpilot.errors import IndicatorCalculationError
from quantpilot.indicators.contracts import (
    EMAParameters,
    EMASeed,
    IndicatorName,
    IndicatorRequest,
    InputProvenance,
    MACDParameters,
    MAParameters,
    RSIParameters,
)
from quantpilot.indicators.engine import calculate, calculate_many

F = Fraction
PRICES = (10, 11, 13, 12, 12, 15, 14)
REQUESTS = (
    IndicatorRequest(IndicatorName.MA, MAParameters(3)),
    IndicatorRequest(IndicatorName.EMA, EMAParameters(3, EMASeed.FIRST)),
    IndicatorRequest(IndicatorName.EMA, EMAParameters(3, EMASeed.SMA)),
    IndicatorRequest(IndicatorName.MACD, MACDParameters(2, 3, 2, EMASeed.FIRST)),
    IndicatorRequest(IndicatorName.MACD, MACDParameters(2, 3, 2, EMASeed.SMA)),
    IndicatorRequest(IndicatorName.RSI, RSIParameters(3)),
)


def synthetic(prices: tuple[int | Decimal, ...] = PRICES, *, gap: bool = False) -> DailyBarsResult:
    """Explicitly synthetic bars; calendar spacing never changes observation count."""
    symbol = StockSymbol("600000", Market.SH)
    start = date(2024, 1, 2)
    days = tuple(start + timedelta(days=i * (3 if gap else 1)) for i in range(len(prices)))
    bars = tuple(
        OHLCVBar(symbol, day, price, price, price, price, 0)
        for day, value in zip(days, prices, strict=True)
        for price in (Decimal(value),)
    )
    request = DailyBarsRequest(symbol, DateRange(start, days[-1] if days else start))
    return DailyBarsResult(request, bars, "independent-math-synthetic", True)


def closed_ema(
    values: tuple[Fraction, ...], span: int, seed: EMASeed
) -> tuple[Fraction | None, ...]:
    """Evaluate finite geometric weights directly, independently at each index."""
    first = 0 if seed is EMASeed.FIRST else span - 1
    if first >= len(values):
        return (None,) * len(values)
    initial = values[0] if first == 0 else sum(values[:span], F(0)) / span
    alpha = F(2, span + 1)
    decay = 1 - alpha
    return (None,) * first + tuple(
        decay ** (t - first) * initial
        + alpha * sum((decay ** (t - j) * values[j] for j in range(first + 1, t + 1)), F(0))
        for t in range(first, len(values))
    )


def closed_rsi(values: tuple[Fraction, ...], period: int) -> tuple[Fraction | None, ...]:
    """Unroll Wilder smoothing as geometric weights over gains and losses."""
    if len(values) <= period:
        return (None,) * len(values)
    changes = tuple(b - a for a, b in zip(values[:-1], values[1:], strict=True))
    gains = tuple(max(change, F(0)) for change in changes)
    losses = tuple(max(-change, F(0)) for change in changes)
    decay = F(period - 1, period)

    def average(moves: tuple[Fraction, ...], t: int) -> Fraction:
        initial = sum(moves[:period], F(0)) / period
        return decay ** (t - period) * initial + sum(
            (decay ** (t - j - 1) * moves[j] / period for j in range(period, t)), F(0)
        )

    output: list[Fraction | None] = [None] * period
    for t in range(period, len(values)):
        gain, loss = average(gains, t), average(losses, t)
        output.append(100 * gain / (gain + loss) if gain + loss else F(50))
    return tuple(output)


def oracle(
    request: IndicatorRequest, values: tuple[Fraction, ...] = tuple(map(F, PRICES))
) -> dict[str, tuple[Fraction | None, ...]]:
    parameters = request.parameters
    if isinstance(parameters, MAParameters):
        n = parameters.window
        return {
            "ma": (None,) * min(n - 1, len(values))
            + tuple(sum(values[t - n + 1 : t + 1], F(0)) / n for t in range(n - 1, len(values)))
        }
    if isinstance(parameters, EMAParameters):
        return {"ema": closed_ema(values, parameters.span, parameters.seed)}
    if isinstance(parameters, RSIParameters):
        return {"rsi": closed_rsi(values, parameters.period)}
    fast = closed_ema(values, parameters.fast, parameters.seed)
    slow = closed_ema(values, parameters.slow, parameters.seed)
    dif = tuple(None if a is None or b is None else a - b for a, b in zip(fast, slow, strict=True))
    valid_dif = tuple(value for value in dif if value is not None)
    signal = (None,) * (len(values) - len(valid_dif)) + closed_ema(
        valid_dif, parameters.signal, parameters.seed
    )
    histogram = tuple(
        None if a is None or b is None else a - b for a, b in zip(dif, signal, strict=True)
    )
    return dict(
        zip(
            ("fast_ema", "slow_ema", "dif", "signal", "histogram"),
            (fast, slow, dif, signal, histogram),
            strict=True,
        )
    )


def assert_rational(actual: Decimal | None, expected: Fraction | None) -> None:
    if expected is None:
        assert actual is None
    else:
        assert isinstance(actual, Decimal)
        # Compare exact rationals, without ambient Decimal arithmetic or float conversion.
        assert abs(F(actual) - expected) <= F(1, 10**28) * (1 + abs(expected))


@pytest.mark.parametrize("indicator_request", REQUESTS)
def test_closed_fraction_reference_at_every_prefix(indicator_request: IndicatorRequest) -> None:
    expected = oracle(indicator_request)
    data = synthetic(gap=True)
    original = repr(data)
    for length in range(len(PRICES) + 1):
        result = calculate(replace(data, bars=data.bars[:length]), indicator_request)
        assert result.dates == tuple(bar.trade_date for bar in data.bars[:length])
        assert tuple(series.name for series in result.series) == tuple(expected)
        for series in result.series:
            target = expected[series.name][:length]
            assert len(series.values) == length
            assert series.warmup_count == next(
                (i for i, value in enumerate(target) if value is not None), length
            )
            for actual, reference in zip(series.values, target, strict=True):
                assert_rational(actual, reference)
    assert repr(data) == original


def test_hand_calculated_vectors_anchor_independent_oracles() -> None:
    values = tuple(map(F, PRICES))
    assert closed_ema(values, 3, EMASeed.FIRST) == (
        F(10),
        F(21, 2),
        F(47, 4),
        F(95, 8),
        F(191, 16),
        F(431, 32),
        F(879, 64),
    )
    assert closed_ema(values, 3, EMASeed.SMA) == (
        None,
        None,
        F(34, 3),
        F(35, 3),
        F(71, 6),
        F(161, 12),
        F(329, 24),
    )
    assert closed_rsi(values, 3) == (None, None, None, F(75), F(75), F(3900, 43), F(7800, 113))
    assert oracle(REQUESTS[3])["histogram"] == (
        F(0),
        F(1, 18),
        F(13, 108),
        F(-11, 216),
        F(-211, 3888),
        F(3095, 23328),
        F(-2153, 46656),
    )
    assert oracle(REQUESTS[4])["histogram"] == (
        None,
        None,
        None,
        F(-2, 9),
        F(-23, 162),
        F(85, 972),
        F(-5, 72),
    )


@pytest.mark.parametrize("indicator_request", REQUESTS)
def test_strict_prefix_and_future_extremes(indicator_request: IndicatorRequest) -> None:
    data = synthetic()
    complete = calculate(data, indicator_request)
    for length in range(len(PRICES) + 1):
        prefix = calculate(replace(data, bars=data.bars[:length]), indicator_request)
        altered_prices = PRICES[:length] + (Decimal("1E100"),) * (len(PRICES) - length)
        altered = calculate(synthetic(altered_prices), indicator_request)
        for whole, short, changed in zip(
            complete.series, prefix.series, altered.series, strict=True
        ):
            assert whole.values[:length] == short.values == changed.values[:length]


@pytest.mark.parametrize("indicator_request", REQUESTS)
def test_dates_gaps_do_not_add_observations(indicator_request: IndicatorRequest) -> None:
    contiguous = calculate(synthetic(), indicator_request)
    gapped = calculate(synthetic(gap=True), indicator_request)
    assert contiguous.dates != gapped.dates
    assert contiguous.series == gapped.series


@pytest.mark.parametrize("seed", tuple(EMASeed))
def test_changed_start_changes_initialization(seed: EMASeed) -> None:
    request = IndicatorRequest(IndicatorName.EMA, EMAParameters(3, seed))
    data = synthetic()
    complete = calculate(data, request).series[0].values
    shifted = calculate(replace(data, bars=data.bars[1:]), request).series[0].values
    index = 0 if seed is EMASeed.FIRST else 2
    assert shifted[index] != complete[index + 1]


def test_ambient_context_is_isolated_and_restored() -> None:
    data = synthetic()
    baseline = calculate_many(data, REQUESTS)
    with localcontext() as ambient:
        ambient.prec = 3
        ambient.rounding = ROUND_DOWN
        ambient.Emax = 4
        ambient.Emin = -4
        ambient.traps[Inexact] = True
        ambient.flags[Inexact] = True
        before = ambient.copy()
        assert calculate_many(data, REQUESTS) == baseline
        assert ambient.prec == before.prec
        assert ambient.rounding == before.rounding
        assert (ambient.Emin, ambient.Emax) == (before.Emin, before.Emax)
        assert ambient.traps == before.traps
        assert ambient.flags == before.flags


def test_ma_recovers_small_values_after_large_value_leaves_window() -> None:
    request = IndicatorRequest(IndicatorName.MA, MAParameters(2))
    result = calculate(synthetic((Decimal("1E100"), 1, 1)), request)
    assert result.series[0].values == (None, Decimal("5E99"), Decimal(1))


@pytest.mark.parametrize(
    ("prices", "expected"),
    [((10, 10, 10, 10, 10), 50), ((10, 11, 12, 13, 14), 100), ((14, 13, 12, 11, 10), 0)],
)
def test_rsi_wilder_edges(prices: tuple[int, ...], expected: int) -> None:
    result = calculate(synthetic(prices), IndicatorRequest(IndicatorName.RSI, RSIParameters(3)))
    assert result.series[0].values == (None, None, None, Decimal(expected), Decimal(expected))


def test_rsi_period_one_uses_current_change_and_explicit_flat_policy() -> None:
    request = IndicatorRequest(IndicatorName.RSI, RSIParameters(1))
    assert calculate(synthetic((10, 11, 11, 10, 12)), request).series[0].values == (
        None,
        Decimal(100),
        Decimal(50),
        Decimal(0),
        Decimal(100),
    )


def test_adjustment_and_revision_identity_remain_traceable() -> None:
    data = synthetic()
    adjusted = replace(
        data,
        request=replace(data.request, adjustment=Adjustment.QFQ),
        adjustment_as_of=date(2024, 1, 10),
    )
    first = calculate(data, REQUESTS[0], provenance=InputProvenance(revision="synthetic-r1"))
    second = calculate(data, REQUESTS[0], provenance=InputProvenance(revision="synthetic-r2"))
    qfq = calculate(adjusted, REQUESTS[0])
    later_snapshot = calculate(replace(adjusted, adjustment_as_of=date(2024, 1, 11)), REQUESTS[0])
    assert first.series == second.series == qfq.series == later_snapshot.series
    assert first.input_metadata.input_hash == second.input_metadata.input_hash
    assert first.input_metadata.provenance.revision == "synthetic-r1"
    assert second.input_metadata.provenance.revision == "synthetic-r2"
    assert (
        len(
            {
                first.input_metadata.input_hash,
                qfq.input_metadata.input_hash,
                later_snapshot.input_metadata.input_hash,
            }
        )
        == 3
    )
    changed = calculate(synthetic(PRICES[:-1] + (16,)), REQUESTS[0])
    assert changed.input_metadata.input_hash != first.input_metadata.input_hash


def test_unrepresentable_input_fails_explicitly_with_cause() -> None:
    with pytest.raises(IndicatorCalculationError) as caught:
        calculate(synthetic((Decimal("1E1000000"),)), REQUESTS[1])
    assert caught.value.__cause__ is not None


@pytest.mark.parametrize(
    "indicator_request",
    (
        *(IndicatorRequest(IndicatorName.MA, MAParameters(n)) for n in (1, 5, 50)),
        *(
            IndicatorRequest(IndicatorName.EMA, EMAParameters(n, seed))
            for n in (1, 5, 20)
            for seed in EMASeed
        ),
        *(
            IndicatorRequest(IndicatorName.MACD, MACDParameters(f, s, g, seed))
            for f, s, g in ((1, 5, 1), (12, 26, 9))
            for seed in EMASeed
        ),
        *(IndicatorRequest(IndicatorName.RSI, RSIParameters(n)) for n in (1, 2, 14, 50)),
    ),
)
def test_extended_closed_reference_parameters_and_prefixes(indicator_request):
    values = tuple(10 + (i * 7) % 23 for i in range(40))
    source = synthetic(values, gap=True)
    expected = oracle(indicator_request, tuple(map(F, values)))
    result = calculate(source, indicator_request)
    for component in result.series:
        for actual, reference in zip(component.values, expected[component.name], strict=True):
            assert_rational(actual, reference)
    for length in (0, 1, 2, 14, 25, 26, 33, 34, 39):
        shorter = calculate(replace(source, bars=source.bars[:length]), indicator_request)
        assert tuple(item.values for item in shorter.series) == tuple(
            item.values[:length] for item in result.series
        )
