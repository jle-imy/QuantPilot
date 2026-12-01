"""Point-in-time screen and full-history detail adapters."""

from dataclasses import replace
from datetime import UTC, timedelta
from decimal import Decimal

import pytest

from quantpilot.analysis_view import build_view
from quantpilot.data.contracts import Adjustment, DateRange, StockSymbol
from quantpilot.errors import DataValidationError
from quantpilot.indicators.contracts import IndicatorName, IndicatorRequest, MAParameters
from quantpilot.research.contracts import content_hash
from quantpilot.screener.inputs import SYNTHETIC_SOURCE_ID, SyntheticBarVersion, SyntheticPool
from quantpilot.screener.service import ScreenStatus, screen_pool
from quantpilot.screener.synthetic import DEMO_CUTOFF, DEMO_SCREEN_DATE, make_demo_pool
from quantpilot.screener.workspace import detail_source, screen_watchlist

_LIMIT = Decimal("1000")
_PASSES = StockSymbol.parse("000001.SZ")
_LATE = StockSymbol.parse("000005.SZ")
_NO_HISTORY = StockSymbol.parse("000007.SZ")
_UNKNOWN = StockSymbol.parse("000008.SZ")
_MA20 = (IndicatorRequest(IndicatorName.MA, MAParameters(20)),)


def test_watchlist_separates_unknown_symbols_and_loaded_members_without_bars() -> None:
    fixture = make_demo_pool()
    pool = replace(fixture, symbols=(*fixture.symbols, _NO_HISTORY))
    report, unknown = screen_watchlist(
        pool, (_NO_HISTORY, _UNKNOWN, _PASSES, _UNKNOWN), DEMO_SCREEN_DATE, DEMO_CUTOFF, _LIMIT
    )
    passing, no_history = report.results
    assert unknown == (_UNKNOWN,)
    assert passing.symbol == _PASSES
    assert passing.status is ScreenStatus.SELECTED
    assert no_history.symbol == _NO_HISTORY
    assert no_history.status is ScreenStatus.INDETERMINATE
    assert no_history.reasons == ("no_bar_at_cutoff",)
    assert no_history.input_versions == ()

    single, unknown = screen_watchlist(pool, (_PASSES,), DEMO_SCREEN_DATE, DEMO_CUTOFF, _LIMIT)
    assert single.results == (passing,)
    assert unknown == ()


def test_only_unknown_watchlist_keeps_request_validation() -> None:
    pool = make_demo_pool()
    report, unknown = screen_watchlist(pool, (_UNKNOWN,), DEMO_SCREEN_DATE, DEMO_CUTOFF, _LIMIT)
    assert report.results == ()
    assert unknown == (_UNKNOWN,)
    with pytest.raises(DataValidationError, match="finite nonnegative Decimal"):
        screen_watchlist(pool, (_UNKNOWN,), DEMO_SCREEN_DATE, DEMO_CUTOFF, Decimal("NaN"))


def test_detail_allows_empty_history_for_loaded_symbols() -> None:
    pool = SyntheticPool((_NO_HISTORY,), ())
    source = detail_source(pool, _NO_HISTORY, DEMO_SCREEN_DATE, DEMO_CUTOFF)
    assert source.data.provider == SYNTHETIC_SOURCE_ID
    assert source.data.is_synthetic and source.data.request.adjustment is Adjustment.NONE
    assert source.data.request.date_range == DateRange(DEMO_SCREEN_DATE, DEMO_SCREEN_DATE)
    assert source.data.bars == ()
    assert source.provenance.observed_at is None
    assert build_view(source, _MA20).indicators[0].dates == ()
    with pytest.raises(DataValidationError, match="loaded in the synthetic pool"):
        detail_source(pool, _UNKNOWN, DEMO_SCREEN_DATE, DEMO_CUTOFF)


def test_detail_uses_full_history_and_respects_late_same_day_receipt() -> None:
    pool = make_demo_pool()
    source = detail_source(pool, _PASSES, DEMO_SCREEN_DATE, DEMO_CUTOFF)
    single, _ = screen_watchlist(pool, (_PASSES,), DEMO_SCREEN_DATE, DEMO_CUTOFF, _LIMIT)
    versions = single.results[0].input_versions
    assert len(versions) == 20 and len(source.data.bars) == 21
    assert source.data.bars[1:] == tuple(version.bar for version in versions)
    assert source.data.bars[0].trade_date < versions[0].bar.trade_date
    expected_ma = (None,) * 19 + (Decimal("10"), Decimal("10.1"))
    assert build_view(source, _MA20).indicators[0].series[0].values == expected_ma

    later = DEMO_CUTOFF + timedelta(hours=1)
    before = detail_source(pool, _LATE, DEMO_SCREEN_DATE, DEMO_CUTOFF)
    after = detail_source(pool, _LATE, DEMO_SCREEN_DATE, later)
    assert len(before.data.bars) == 20
    assert before.data.bars[-1].trade_date == DEMO_SCREEN_DATE - timedelta(days=2)
    assert after.data.bars[:-1] == before.data.bars
    assert after.data.bars[-1].trade_date == DEMO_SCREEN_DATE
    assert after.provenance.observed_at == later.astimezone(UTC)
    assert after.provenance.source_content_hash != before.provenance.source_content_hash


def test_detail_binds_ordered_snapshots_and_isolates_late_revisions_and_future_bars() -> None:
    pool = make_demo_pool()
    first, *remaining = (version for version in pool.versions if version.bar.symbol == _PASSES)
    first_revision_at = DEMO_CUTOFF + timedelta(hours=2)
    restored_at = first_revision_at + timedelta(hours=1)
    new_price = Decimal("11")
    changed_bar = replace(first.bar, open=new_price, high=new_price, low=new_price, close=new_price)
    revised = SyntheticBarVersion.create(changed_bar, first_revision_at, previous=first)
    restored = SyntheticBarVersion.create(first.bar, restored_at, previous=revised)
    future_date = DEMO_SCREEN_DATE + timedelta(days=1)
    future_cutoff = DEMO_CUTOFF + timedelta(days=1)
    future = SyntheticBarVersion.create(replace(first.bar, trade_date=future_date), future_cutoff)
    extended = replace(pool, versions=(*pool.versions, revised, restored, future))

    original = detail_source(pool, _PASSES, DEMO_SCREEN_DATE, DEMO_CUTOFF)
    assert detail_source(extended, _PASSES, DEMO_SCREEN_DATE, DEMO_CUTOFF) == original
    changed = detail_source(extended, _PASSES, DEMO_SCREEN_DATE, first_revision_at)
    assert changed.data.bars == (changed_bar, *original.data.bars[1:])
    assert changed.provenance.observed_at == first_revision_at.astimezone(UTC)
    snapshot_ids = (
        revised.snapshot.snapshot_id,
        *(version.snapshot.snapshot_id for version in remaining),
    )
    assert changed.provenance.source_content_hash == content_hash(
        (SYNTHETIC_SOURCE_ID, str(_PASSES), snapshot_ids)
    )

    same_bars_new_version = detail_source(extended, _PASSES, DEMO_SCREEN_DATE, restored_at)
    assert same_bars_new_version.data == original.data
    assert same_bars_new_version.provenance.revision != original.provenance.revision
    assert (
        same_bars_new_version.provenance.source_content_hash
        != original.provenance.source_content_hash
    )
    assert (
        detail_source(extended, _PASSES, DEMO_SCREEN_DATE, future_cutoff) == same_bars_new_version
    )
    assert detail_source(extended, _PASSES, future_date, future_cutoff).data.bars[-1] == future.bar

    before = screen_pool(pool, DEMO_SCREEN_DATE, DEMO_CUTOFF, _LIMIT).results[0]
    after = screen_pool(extended, DEMO_SCREEN_DATE, first_revision_at, _LIMIT).results[0]
    assert before == after  # The revised observation predates the 20-bar screening window.


def test_detail_waits_for_seal_and_preserves_actual_receipt_time() -> None:
    last = make_demo_pool().versions[-1]
    snapshot = last.snapshot
    sealed = snapshot.sealed_at + timedelta(minutes=15)
    version = replace(last, snapshot=replace(snapshot, sealed_at=sealed))
    symbol = last.bar.symbol
    pool = SyntheticPool((symbol,), (version,))
    assert not detail_source(pool, symbol, DEMO_SCREEN_DATE, snapshot.sealed_at).data.bars
    source = detail_source(pool, symbol, DEMO_SCREEN_DATE, sealed)
    assert source.data.bars == (last.bar,)
    assert source.provenance.observed_at == snapshot.evidence.received_at.astimezone(UTC)
