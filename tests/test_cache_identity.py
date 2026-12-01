"""Pure cache identity contracts; no disk or network activity."""

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import pytest

from quantpilot.data import Adjustment, DailyBarsRequest, DateRange, StockSymbol
from quantpilot.data.cache.models import CacheIdentity, validate_identity, validate_utc
from quantpilot.errors import DataValidationError


def identity():
    return CacheIdentity(
        DailyBarsRequest(
            StockSymbol.parse("600000.SH"), DateRange(date(2024, 1, 2), date(2024, 1, 5))
        ),
        "synthetic-fixture",
        "synthetic",
        "1",
        "1",
        True,
    )


def test_identity_is_deterministic_and_uses_only_a_safe_digest():
    value = identity()
    assert value.key == identity().key == validate_identity(value).key
    assert len(value.key) == 64 and set(value.key) <= set("0123456789abcdef")
    # These values never become path components.
    assert replace(value, source="../../CON").key != value.key


@pytest.mark.parametrize(
    "field,value",
    [
        ("source", "another-source"),
        ("provider_id", "other"),
        ("provider_version", "2"),
        ("adapter_version", "2"),
        ("normalized_schema_version", 2),
        ("is_synthetic", False),
    ],
)
def test_source_versions_and_synthetic_flag_are_separate_keys(field, value):
    original = identity()
    assert replace(original, **{field: value}).key != original.key


def test_symbol_market_exact_interval_and_snapshot_cannot_share_keys():
    original = identity()
    variants = [original]
    for symbol in ("000001.SZ", "600000.SZ"):
        variants.append(
            replace(original, request=replace(original.request, symbol=StockSymbol.parse(symbol)))
        )
    variants.append(
        replace(
            original,
            request=replace(
                original.request, date_range=DateRange(date(2024, 1, 2), date(2024, 1, 4))
            ),
        )
    )
    for mode in (Adjustment.QFQ, Adjustment.HFQ):
        for snapshot in (date(2024, 2, 1), date(2024, 2, 2)):
            variants.append(
                replace(
                    original,
                    request=replace(original.request, adjustment=mode),
                    adjustment_as_of=snapshot,
                )
            )
    assert len({v.key for v in variants}) == len(variants)


@pytest.mark.parametrize(
    "change",
    [
        {"source": ""},
        {"provider_version": " 1"},
        {"adapter_version": None},
        {"is_synthetic": 1},
        {"normalized_schema_version": True},
        {"normalized_schema_version": 0},
        {"adjustment_as_of": date(2024, 1, 1)},
    ],
)
def test_invalid_identity_metadata_is_rejected(change):
    with pytest.raises(DataValidationError):
        replace(identity(), **change)


def test_adjusted_identity_requires_a_pinned_snapshot():
    original = identity()
    with pytest.raises(DataValidationError):
        replace(original, request=replace(original.request, adjustment=Adjustment.QFQ))


def test_identity_rechecks_tampered_nested_contracts():
    value = identity()
    object.__setattr__(value.request.symbol, "code", "invalid")
    with pytest.raises(DataValidationError):
        validate_identity(value)


def test_utc_timestamp_requires_an_aware_zero_offset():
    validate_utc(datetime(2024, 1, 1, tzinfo=UTC))
    for value in (datetime(2024, 1, 1), date(2024, 1, 1), None):
        with pytest.raises(DataValidationError):
            validate_utc(value)
    assert timedelta(0) == datetime.now(UTC).utcoffset()
