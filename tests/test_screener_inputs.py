"""Synthetic screening input boundaries and point-in-time version selection."""

from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal, localcontext
from typing import cast

import pytest

from quantpilot.data.contracts import OHLCVBar, StockSymbol
from quantpilot.governance.contracts import DataClass, GovernanceError
from quantpilot.governance.temporal import AvailabilityBasis
from quantpilot.screener.inputs import SyntheticBarVersion, SyntheticPool, exchange_close

_DAY = date(2026, 4, 30)
_CLOSE = exchange_close(_DAY)
_SYMBOL = StockSymbol.parse("000001.SZ")


def _bar(amount: str = "1000") -> OHLCVBar:
    price = Decimal("10")
    return OHLCVBar(_SYMBOL, _DAY, price, price, price, price, 100, Decimal(amount))


def test_snapshot_must_bind_synthetic_source_economic_date_and_content() -> None:
    version = SyntheticBarVersion.create(_bar(), _CLOSE)
    evidence = version.snapshot.evidence
    wrong_source = replace(version.snapshot, source_identity="a" * 64)
    wrong_date = replace(
        version.snapshot, evidence=replace(evidence, economic_date=_DAY - timedelta(days=1))
    )
    real_snapshot = replace(
        version.snapshot,
        data_class=DataClass.REAL_UNVERIFIED,
        evidence=replace(evidence, basis=AvailabilityBasis.RECEIPT),
    )
    for bar, snapshot in (
        (version.bar, wrong_source),
        (version.bar, wrong_date),
        (version.bar, real_snapshot),
        (_bar("1200"), version.snapshot),
    ):
        with pytest.raises(GovernanceError):
            SyntheticBarVersion(bar, snapshot)


def test_pool_membership_is_explicit_unique_and_synthetic_versions_are_required() -> None:
    version = SyntheticBarVersion.create(_bar(), _CLOSE)
    with pytest.raises(GovernanceError, match="membership must be unique"):
        SyntheticPool((_SYMBOL, _SYMBOL), (version,))
    with pytest.raises(GovernanceError, match="outside pool membership"):
        SyntheticPool((StockSymbol.parse("000002.SZ"),), (version,))
    with pytest.raises(GovernanceError, match="explicitly synthetic bar versions"):
        SyntheticPool((_SYMBOL,), (cast(SyntheticBarVersion, version.bar),))


def test_bar_content_hash_is_stable_across_decimal_exponent_casing() -> None:
    bar = _bar("1E+2")
    with localcontext() as context:
        context.capitals = 0
        lower = SyntheticBarVersion.create(bar, _CLOSE)
        assert str(bar.amount) == "1e+2"

        context.capitals = 1
        upper = SyntheticBarVersion.create(bar, _CLOSE)
        pool = SyntheticPool((_SYMBOL,), (lower,))
        assert pool.known_versions(_DAY, _CLOSE) == (lower,)
        assert str(bar.amount) == "1E+2"

    assert lower.snapshot.content_hash == upper.snapshot.content_hash


def test_bar_cannot_be_received_before_its_synthetic_close() -> None:
    with pytest.raises(GovernanceError, match="cannot precede its synthetic close"):
        SyntheticBarVersion.create(_bar(), _CLOSE - timedelta(microseconds=1))


@pytest.mark.parametrize("value", ["0001-01-01T00:00:00+08:00", "9999-12-31T23:00:00-08:00"])
def test_factory_and_cutoff_report_unrepresentable_utc_dates(value: str) -> None:
    timestamp = datetime.fromisoformat(value)
    with pytest.raises(GovernanceError, match="outside the supported UTC date range"):
        SyntheticBarVersion.create(_bar(), timestamp)
    with pytest.raises(GovernanceError, match="outside the supported UTC date range"):
        SyntheticPool((_SYMBOL,), ()).known_versions(_DAY, timestamp)


def test_snapshot_log_rejects_invalid_history_and_deduplicates_exact_repeats() -> None:
    original = SyntheticBarVersion.create(_bar(), _CLOSE)
    later = _CLOSE + timedelta(hours=1)
    revised = SyntheticBarVersion.create(_bar("1200"), later, previous=original)
    with pytest.raises(GovernanceError, match="chain must begin with revision one"):
        SyntheticPool((_SYMBOL,), (revised, original))

    pool = SyntheticPool((_SYMBOL,), (original, revised, original))
    assert pool.versions == (original, revised)
    assert pool.known_versions(_DAY, _CLOSE) == (original,)
    assert pool.known_versions(_DAY, later) == (revised,)


def test_version_is_selectable_at_its_seal_even_if_received_earlier() -> None:
    draft = SyntheticBarVersion.create(_bar(), _CLOSE)
    seal = _CLOSE + timedelta(hours=1)
    version = replace(draft, snapshot=replace(draft.snapshot, sealed_at=seal))
    pool = SyntheticPool((_SYMBOL,), (version,))

    assert pool.known_versions(_DAY, seal - timedelta(microseconds=1)) == ()
    assert pool.known_versions(_DAY, seal) == (version,)
