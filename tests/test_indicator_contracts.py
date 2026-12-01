"""Input/output boundary checks, provenance and read-only cache integration."""

import hashlib
import json
from dataclasses import FrozenInstanceError, replace
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from quantpilot.data.cache.bindings import synthetic_identity
from quantpilot.data.cache.codec import make_record
from quantpilot.data.contracts import DailyBarsRequest, DateRange, OHLCVBar, StockSymbol
from quantpilot.data.serialization import daily_result_as_dict
from quantpilot.data.synthetic import SyntheticDailyBarsProvider
from quantpilot.errors import CacheCorruptError, IndicatorValidationError
from quantpilot.indicator_service import calculate_cached
from quantpilot.indicators.contracts import (
    EMAParameters,
    EMASeed,
    IndicatorName,
    IndicatorRequest,
    IndicatorSeries,
    InputMetadata,
    InputProvenance,
    MACDParameters,
    MAParameters,
    PriceField,
    RSIParameters,
)
from quantpilot.indicators.engine import calculate, calculate_many
from quantpilot.indicators.serialization import indicator_result_as_dict


def data():
    request = DailyBarsRequest(
        StockSymbol.parse("600000.SH"), DateRange(date(2024, 1, 2), date(2024, 1, 5))
    )
    return SyntheticDailyBarsProvider().fetch_daily(request)


def ma_request(window=2):
    return IndicatorRequest(IndicatorName.MA, MAParameters(window))


@pytest.mark.parametrize("parameters", [MAParameters, EMAParameters, RSIParameters])
@pytest.mark.parametrize("invalid", [0, -1, True, "2", 1.5])
def test_parameters_reject_implicit_or_invalid_periods(parameters, invalid):
    with pytest.raises(IndicatorValidationError):
        parameters(invalid)


def test_request_requires_matching_parameter_name_and_supported_policy():
    for constructor in (
        lambda: IndicatorRequest("ma", MAParameters()),
        lambda: IndicatorRequest(IndicatorName.MA, RSIParameters()),
        lambda: IndicatorRequest(IndicatorName.MA, {"window": 2}),
        lambda: IndicatorRequest(IndicatorName.MA, MAParameters(), "close"),
        lambda: replace(ma_request(), calculation_version="2"),
        lambda: replace(ma_request(), precision_policy="float64"),
        lambda: IndicatorRequest(IndicatorName.RSI, RSIParameters(), PriceField.OPEN),
        lambda: MACDParameters(26, 12, 9),
        lambda: MACDParameters(12, 26, False),
        lambda: EMAParameters(2, "first"),
    ):
        with pytest.raises(IndicatorValidationError):
            constructor()


def test_engine_deep_revalidates_frozen_request():
    request = ma_request()
    object.__setattr__(request.parameters, "window", 0)
    with pytest.raises(IndicatorValidationError):
        calculate(data(), request)
    with pytest.raises(IndicatorValidationError):
        calculate(data(), None)
    with pytest.raises(IndicatorValidationError):
        calculate_many(data(), [ma_request()])


@pytest.mark.parametrize("fault", ["order", "duplicate", "bar", "symbol", "request", "bars_list"])
def test_engine_rejects_bad_nested_daily_input_without_repair(fault):
    original = data()
    # Rebuild a bar before mutation: the fixed synthetic provider owns shared immutable constants.
    sample = replace(original, bars=tuple(replace(bar) for bar in original.bars))
    if fault == "order":
        object.__setattr__(sample, "bars", tuple(reversed(sample.bars)))
    elif fault == "duplicate":
        object.__setattr__(sample, "bars", (sample.bars[0], sample.bars[0]))
    elif fault == "bar":
        object.__setattr__(sample.bars[0], "close", Decimal("NaN"))
    elif fault == "symbol":
        object.__setattr__(sample.bars[0], "symbol", StockSymbol.parse("000001.SZ"))
    elif fault == "request":
        object.__setattr__(sample, "request", None)
    else:
        object.__setattr__(sample, "bars", list(sample.bars))
    before = repr(sample)
    with pytest.raises(IndicatorValidationError) as caught:
        calculate(sample, ma_request())
    assert caught.value.__cause__ is not None and repr(sample) == before


def test_all_price_fields_and_rsi_close_boundary():
    source = data()
    bar = OHLCVBar(
        source.request.symbol,
        date(2024, 1, 2),
        Decimal(10),
        Decimal(15),
        Decimal(8),
        Decimal(12),
        1,
    )
    source = replace(source, bars=(bar,))
    for field, expected in zip(PriceField, (10, 15, 8, 12), strict=True):
        result = calculate(source, IndicatorRequest(IndicatorName.MA, MAParameters(1), field))
        assert result.series[0].values == (Decimal(expected),)


def test_batch_is_immutable_aligned_and_does_not_modify_source():
    source = data()
    before = repr(source)
    requests = (
        ma_request(),
        IndicatorRequest(IndicatorName.EMA, EMAParameters(2, EMASeed.SMA)),
        IndicatorRequest(IndicatorName.RSI, RSIParameters(2)),
    )
    results = calculate_many(source, requests)
    assert isinstance(results, tuple) and len(results) == 3
    assert all(result.dates == tuple(bar.trade_date for bar in source.bars) for result in results)
    assert all(result.input_metadata.is_synthetic for result in results)
    assert repr(source) == before
    with pytest.raises(FrozenInstanceError):
        results[0].dates = ()
    with pytest.raises(FrozenInstanceError):
        results[0].series[0].values = ()
    assert calculate_many(source, ()) == ()


def test_input_hash_is_defined_independent_and_preserves_unknown_provenance():
    source = data()
    result = calculate(source, ma_request())
    payload = {"schema": "quantpilot.indicator-input.v1", "data": daily_result_as_dict(source)}
    expected = hashlib.sha256(
        json.dumps(
            payload, sort_keys=True, ensure_ascii=True, separators=(",", ":"), allow_nan=False
        ).encode()
    ).hexdigest()
    assert result.input_metadata.input_hash == expected
    assert result.input_metadata.provenance == InputProvenance()
    report = indicator_result_as_dict(result)
    assert report["series"][0]["values"] == [None, "10.30", "10.40"]
    assert report["series"][0]["defined"] == [False, True, True]
    assert report["dates"] == ["2024-01-02", "2024-01-04", "2024-01-05"]
    assert report["input_metadata"]["historical_availability"] == "unknown"
    assert json.loads(json.dumps(report))["input_metadata"]["revision"] is None


def test_content_and_identity_changes_affect_hash_without_fabricating_values():
    source = data()
    original = calculate(source, ma_request())
    volume_change = replace(source, bars=(replace(source.bars[0], volume=999), *source.bars[1:]))
    changed = calculate(volume_change, ma_request())
    assert changed.series == original.series
    assert changed.input_metadata.input_hash != original.input_metadata.input_hash
    symbol = StockSymbol.parse("000001.SZ")
    other = replace(
        source,
        request=replace(source.request, symbol=symbol),
        bars=tuple(replace(bar, symbol=symbol) for bar in source.bars),
    )
    for variant in (
        other,
        replace(source, provider="another-synthetic-source"),
        replace(source, is_synthetic=False),
    ):
        result = calculate(variant, ma_request())
        assert result.series == original.series
        assert result.input_metadata.input_hash != original.input_metadata.input_hash
    # The false flag above is an artificial identity test, not actual market data.


@pytest.mark.parametrize(
    "change",
    [
        {"revision": ""},
        {"revision": " spaced "},
        {"source_content_hash": "bad"},
        {"observed_at": datetime(2026, 11, 12)},
        {"revision": True},
    ],
)
def test_provenance_rejects_unusable_metadata(change):
    with pytest.raises(IndicatorValidationError):
        InputProvenance(**change)


def test_cache_bridge_preserves_verified_revision_without_io(monkeypatch):
    source = data()
    record = make_record(
        synthetic_identity(source.request),
        source,
        datetime(2026, 11, 12, tzinfo=UTC),
        refresh_reason="synthetic-test",
    )
    from quantpilot.data.cache.store import LocalDailyBarsCache

    def forbidden(*args, **kwargs):
        pytest.fail("indicator bridge must not read or write the filesystem")

    monkeypatch.setattr(LocalDailyBarsCache, "read", forbidden)
    monkeypatch.setattr(LocalDailyBarsCache, "write", forbidden)
    result = calculate_cached(record, (ma_request(),))[0]
    assert result.input_metadata.provenance == InputProvenance(
        record.revision, record.content_hash, record.observed_at
    )
    assert result.input_metadata.input_hash != record.content_hash
    forged = replace(record, content_hash="0" * 64)
    with pytest.raises(CacheCorruptError):
        calculate_cached(forged, (ma_request(),))


@pytest.mark.parametrize("values", [(Decimal("NaN"),), (1,), (Decimal(1), None), [Decimal(1)]])
def test_component_rejects_invalid_values_and_interior_missing(values):
    with pytest.raises(IndicatorValidationError):
        IndicatorSeries("ma", values)


@pytest.mark.parametrize(
    "fault",
    [
        "date_order",
        "datetime",
        "date_range",
        "length",
        "name",
        "warmup",
        "negative",
        "metadata",
        "components",
    ],
)
def test_result_contract_rejects_invalid_output(fault):
    result = calculate(data(), ma_request())
    if fault == "date_order":
        changes = {"dates": tuple(reversed(result.dates))}
    elif fault == "datetime":
        changes = {"dates": (datetime(2024, 1, 2), *result.dates[1:])}
    elif fault == "date_range":
        changes = {"dates": (date(2023, 1, 2), *result.dates[1:])}
    elif fault == "metadata":
        changes = {"input_metadata": None}
    elif fault == "components":
        changes = {"series": ()}
    else:
        component = {
            "length": IndicatorSeries("ma", (None,)),
            "name": IndicatorSeries("wrong", result.series[0].values),
            "warmup": IndicatorSeries("ma", (Decimal(1),) * 3),
            "negative": IndicatorSeries("ma", (None, Decimal(-1), Decimal(1))),
        }[fault]
        changes = {"series": (component,)}
    with pytest.raises(IndicatorValidationError):
        replace(result, **changes)


def test_result_serialization_rechecks_frozen_output_and_rsi_range():
    result = calculate(data(), IndicatorRequest(IndicatorName.RSI, RSIParameters(1)))
    with pytest.raises(IndicatorValidationError):
        replace(result, series=(IndicatorSeries("rsi", (None, Decimal(101), Decimal(50))),))
    object.__setattr__(result.series[0], "values", (None, Decimal("Infinity"), Decimal(50)))
    with pytest.raises(IndicatorValidationError):
        indicator_result_as_dict(result)
    with pytest.raises(IndicatorValidationError):
        InputMetadata(data().request, "synthetic", True, None, "invalid")


def test_empty_daily_input_has_empty_dates_and_all_components():
    source = replace(data(), bars=())
    result = calculate(
        source, IndicatorRequest(IndicatorName.MACD, MACDParameters(seed=EMASeed.SMA))
    )
    assert result.dates == () and len(result.series) == 5
    assert all(
        component.values == () and component.warmup_count == 0 for component in result.series
    )
