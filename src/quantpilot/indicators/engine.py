"""Pure application-independent calculation over validated standard daily bars."""

import hashlib
import json
from decimal import Decimal

from quantpilot.data.contracts import DailyBarsResult, OHLCVBar
from quantpilot.data.quality import revalidate_result
from quantpilot.data.serialization import daily_result_as_dict
from quantpilot.errors import DataValidationError, IndicatorValidationError
from quantpilot.indicators import algorithms
from quantpilot.indicators.contracts import (
    INPUT_HASH_SCHEMA,
    EMAParameters,
    IndicatorRequest,
    IndicatorResult,
    IndicatorSeries,
    InputMetadata,
    InputProvenance,
    MACDParameters,
    MAParameters,
    PriceField,
    SeriesValues,
    expected_series,
    revalidate_provenance,
    revalidate_request,
)


def _price(bar: OHLCVBar, field: PriceField) -> Decimal:
    if field is PriceField.OPEN:
        return bar.open
    if field is PriceField.HIGH:
        return bar.high
    if field is PriceField.LOW:
        return bar.low
    return bar.close


def _metadata(data: DailyBarsResult, provenance: InputProvenance) -> InputMetadata:
    payload = {"schema": INPUT_HASH_SCHEMA, "data": daily_result_as_dict(data)}
    encoded = json.dumps(
        payload, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    return InputMetadata(
        data.request,
        data.provider,
        data.is_synthetic,
        data.adjustment_as_of,
        hashlib.sha256(encoded).hexdigest(),
        provenance,
    )


def _calculate(
    data: DailyBarsResult, request: IndicatorRequest, metadata: InputMetadata
) -> IndicatorResult:
    prices = tuple(_price(bar, request.price_field) for bar in data.bars)
    parameters = request.parameters
    components: tuple[SeriesValues, ...]
    if isinstance(parameters, MAParameters):
        components = (algorithms.ma(prices, parameters.window),)
    elif isinstance(parameters, EMAParameters):
        components = (algorithms.ema(prices, parameters.span, parameters.seed),)
    elif isinstance(parameters, MACDParameters):
        components = algorithms.macd(
            prices, parameters.fast, parameters.slow, parameters.signal, parameters.seed
        )
    else:
        components = (algorithms.rsi(prices, parameters.period),)
    series = tuple(
        IndicatorSeries(name, values)
        for (name, _), values in zip(expected_series(request), components, strict=True)
    )
    return IndicatorResult(request, metadata, tuple(bar.trade_date for bar in data.bars), series)


def calculate_many(
    data: DailyBarsResult,
    requests: tuple[IndicatorRequest, ...],
    *,
    provenance: InputProvenance | None = None,
) -> tuple[IndicatorResult, ...]:
    """Validate one input snapshot and compute an ordered immutable batch without I/O.

    Supplied provenance is a caller assertion; this pure boundary cannot authenticate it.
    The independently computed input hash always covers the actual standard input.
    """
    if not isinstance(requests, tuple):
        raise IndicatorValidationError("requests must be an immutable tuple")
    checked_requests = tuple(revalidate_request(request) for request in requests)
    checked_provenance = (
        InputProvenance() if provenance is None else revalidate_provenance(provenance)
    )
    try:
        checked = revalidate_result(data)
    except DataValidationError as exc:
        raise IndicatorValidationError("indicator input violates the daily bars contract") from exc
    metadata = _metadata(checked, checked_provenance)
    return tuple(_calculate(checked, request, metadata) for request in checked_requests)


def calculate(
    data: DailyBarsResult,
    request: IndicatorRequest,
    *,
    provenance: InputProvenance | None = None,
) -> IndicatorResult:
    """Calculate one versioned indicator, preserving dates and source identity."""
    return calculate_many(data, (request,), provenance=provenance)[0]
