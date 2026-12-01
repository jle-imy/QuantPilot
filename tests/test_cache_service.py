"""Cache policy integration with actual temporary files and artificial providers."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pytest

from quantpilot.data import DailyBarsRequest, DateRange, StockSymbol, SyntheticDailyBarsProvider
from quantpilot.data.cache.bindings import synthetic_identity
from quantpilot.data.cache.models import CacheMode, CacheState
from quantpilot.data.cache.service import CachedDailyBarsService
from quantpilot.data.cache.store import LocalDailyBarsCache
from quantpilot.data.quality import revalidate_result
from quantpilot.errors import (
    CacheConflictError,
    CacheCorruptError,
    CachePolicyError,
    DataFetchError,
    DataValidationError,
)


@pytest.fixture
def setup(tmp_path):
    from datetime import date

    request = DailyBarsRequest(
        StockSymbol.parse("600000.SH"), DateRange(date(2024, 1, 2), date(2024, 1, 5))
    )
    identity = synthetic_identity(request)
    result = revalidate_result(SyntheticDailyBarsProvider().fetch_daily(request))
    now = datetime(2026, 11, 12, tzinfo=UTC)
    cache = LocalDailyBarsCache(tmp_path / "cache")
    provider = Mock()
    provider.fetch_daily.return_value = result
    service = CachedDailyBarsService(cache, provider, clock=lambda: now)
    return identity, result, now, cache, provider, service


def seed(setup, *, age=timedelta(0)):
    identity, result, now, cache, _, _ = setup
    return cache.write(identity, result, now - age, refresh_reason="test", expected_revision=None)


def test_miss_inspection_and_cache_only_never_call_provider_or_create_files(setup):
    identity, _, _, cache, provider, service = setup
    assert service.inspect(identity).state is CacheState.MISS
    with pytest.raises(CachePolicyError):
        service.get(identity, allow_network=True)
    provider.fetch_daily.assert_not_called()
    assert not cache.root.exists()


def test_prefer_cache_requires_explicit_provider_permission(setup):
    identity, _, _, cache, provider, service = setup
    with pytest.raises(CachePolicyError, match="allow_network"):
        service.get(identity, mode=CacheMode.PREFER_CACHE)
    provider.fetch_daily.assert_not_called()
    assert not cache.root.exists()


def test_fetch_publish_reopen_and_hit_are_distinct_and_persistent(setup):
    identity, result, now, cache, provider, service = setup
    fresh = service.get(identity, mode=CacheMode.PREFER_CACHE, allow_network=True)
    assert fresh.origin == "provider" and fresh.state is CacheState.HIT
    assert fresh.record.result == result and fresh.record.observed_at == now
    assert fresh.quality.row_count == 3 and fresh.quality.unknowns
    reopened = CachedDailyBarsService(LocalDailyBarsCache(cache.root), clock=lambda: now)
    hit = reopened.get(identity)
    assert hit.origin == "cache" and hit.record == fresh.record
    assert service.get(identity, mode=CacheMode.PREFER_CACHE, allow_network=True).origin == "cache"
    provider.fetch_daily.assert_called_once_with(identity.request)


def test_exact_ttl_boundary_and_explicit_stale_read(setup):
    identity, _, _, _, provider, service = setup
    old = seed(setup, age=timedelta(days=1))
    assert service.inspect(identity).state is CacheState.STALE
    with pytest.raises(CachePolicyError):
        service.get(identity)
    outcome = service.get(identity, allow_stale=True)
    assert outcome.record == old and outcome.state is CacheState.STALE
    assert outcome.stale_reason == "max_age_reached" and outcome.origin == "cache"
    provider.fetch_daily.assert_not_called()


def test_stale_prefer_cache_refreshes_only_when_authorized(setup):
    identity, _, _, _, provider, service = setup
    old = seed(setup, age=timedelta(days=2))
    outcome = service.get(identity, mode=CacheMode.PREFER_CACHE, allow_network=True)
    assert outcome.record.previous_revision == old.revision
    assert outcome.record.revision != old.revision
    assert outcome.changes is not None and not outcome.changes.changed
    assert outcome.state is CacheState.HIT
    provider.fetch_daily.assert_called_once()


@pytest.mark.parametrize("stale_if_error", [False, True])
def test_fetch_failure_keeps_old_bytes_and_never_claims_refresh_success(setup, stale_if_error):
    identity, _, _, cache, provider, service = setup
    old = seed(setup, age=timedelta(days=2))
    target = cache.root / f"{identity.key}.json"
    before = target.read_bytes()
    error = DataFetchError("artificial offline failure")
    provider.fetch_daily.side_effect = error
    if stale_if_error:
        outcome = service.get(
            identity, mode=CacheMode.REFRESH, allow_network=True, stale_if_error=True
        )
        assert outcome.record == old and outcome.origin == "cache"
        assert outcome.state is CacheState.STALE and outcome.refresh_error == "DataFetchError"
    else:
        with pytest.raises(DataFetchError) as caught:
            service.get(identity, mode=CacheMode.REFRESH, allow_network=True)
        assert caught.value is error
    assert target.read_bytes() == before


@pytest.mark.parametrize("bad_kind", ["wrong_source", "wrong_synthetic", "bad_bar", "empty"])
def test_failed_validation_or_empty_replacement_preserves_good_cache(setup, bad_kind):
    identity, result, _, cache, provider, service = setup
    old = seed(setup)
    if bad_kind == "wrong_source":
        result = replace(result, provider="wrong")
    elif bad_kind == "wrong_synthetic":
        result = replace(result, is_synthetic=False)  # Explicit artificial provenance mismatch.
    elif bad_kind == "bad_bar":
        object.__setattr__(result.bars[0], "volume", -1)
    else:
        result = replace(result, bars=())
    provider.fetch_daily.return_value = result
    with pytest.raises((DataValidationError, CachePolicyError)):
        service.get(identity, mode=CacheMode.REFRESH, allow_network=True, stale_if_error=True)
    assert cache.read(identity) == old


def test_explicit_empty_refresh_records_removed_dates(setup):
    identity, result, _, cache, provider, service = setup
    old = seed(setup)
    provider.fetch_daily.return_value = replace(result, bars=())
    outcome = service.get(
        identity, mode=CacheMode.REFRESH, allow_network=True, allow_empty_refresh=True
    )
    assert not outcome.record.result.bars
    assert outcome.changes.removed_dates == tuple(bar.trade_date for bar in old.result.bars)
    assert cache.read(identity) == outcome.record


def test_corrupt_is_visible_and_never_hidden_by_refresh_or_fallback(setup):
    identity, _, _, cache, provider, service = setup
    seed(setup)
    target = cache.root / f"{identity.key}.json"
    target.write_bytes(b"{truncated")
    inspected = service.inspect(identity)
    assert inspected.state is CacheState.CORRUPT
    assert isinstance(inspected.error, CacheCorruptError) and inspected.error.__cause__ is not None
    with pytest.raises(CacheCorruptError):
        service.get(identity, mode=CacheMode.REFRESH, allow_network=True, stale_if_error=True)
    provider.fetch_daily.assert_not_called()
    assert target.read_bytes() == b"{truncated"


def test_refresh_race_cannot_overwrite_a_newer_publication(setup):
    identity, result, now, cache, provider, service = setup
    old = seed(setup)
    winner = None

    def competing_update(request):
        nonlocal winner
        winner = cache.write(
            identity, result, now, refresh_reason="competing", expected_revision=old.revision
        )
        return result

    provider.fetch_daily.side_effect = competing_update
    with pytest.raises(CacheConflictError):
        service.get(identity, mode=CacheMode.REFRESH, allow_network=True, stale_if_error=True)
    assert cache.read(identity) == winner


def test_future_observation_is_stale_and_cannot_be_overwritten(setup):
    identity, _, _, _, provider, service = setup
    old = seed(setup, age=-timedelta(days=1))
    assert service.inspect(identity).reason == "future_observation"
    assert service.get(identity, allow_stale=True).record == old
    with pytest.raises(CachePolicyError, match="clock"):
        service.get(identity, mode=CacheMode.REFRESH, allow_network=True)
    provider.fetch_daily.assert_not_called()


def test_backwards_clock_during_fetch_preserves_old_cache(setup):
    identity, _, now, cache, provider, _ = setup
    old = seed(setup)
    times = iter((now, now - timedelta(seconds=1)))
    service = CachedDailyBarsService(cache, provider, clock=lambda: next(times))
    with pytest.raises(CachePolicyError, match="clock moved"):
        service.get(identity, mode=CacheMode.REFRESH, allow_network=True)
    assert cache.read(identity) == old


@pytest.mark.parametrize(
    "options",
    [
        {"mode": "refresh"},
        {"allow_network": 1},
        {"max_age": -1},
        {"max_age": -timedelta(seconds=1)},
    ],
)
def test_invalid_policy_input_rejected_before_provider(setup, options):
    identity, _, _, _, provider, service = setup
    with pytest.raises(DataValidationError):
        service.get(identity, **options)
    provider.fetch_daily.assert_not_called()


def test_status_distinguishes_incompatible_and_unavailable(setup):
    identity, _, now, cache, provider, service = setup
    assert (
        service.inspect(replace(identity, normalized_schema_version=2)).state
        is CacheState.INCOMPATIBLE
    )
    cache.root.write_text("blocks directory", encoding="utf-8")
    assert service.inspect(identity).state is CacheState.UNAVAILABLE
    provider.fetch_daily.assert_not_called()


def test_missing_provider_and_zero_ttl_are_explicit(setup):
    identity, _, now, cache, _, _ = setup
    service = CachedDailyBarsService(cache, clock=lambda: now)
    with pytest.raises(CachePolicyError, match="provider is required"):
        service.get(identity, mode=CacheMode.REFRESH, allow_network=True)
    seed(setup)
    assert service.inspect(identity, max_age=timedelta(0)).state is CacheState.STALE


def test_slow_failed_refresh_recomputes_freshness_at_fallback(setup):
    identity, _, now, cache, provider, _ = setup
    seed(setup, age=timedelta(hours=23))
    times = iter((now, now + timedelta(hours=2)))
    service = CachedDailyBarsService(cache, provider, clock=lambda: next(times))
    provider.fetch_daily.side_effect = DataFetchError("artificial slow network failure")
    outcome = service.get(identity, mode=CacheMode.REFRESH, allow_network=True, stale_if_error=True)
    assert outcome.state is CacheState.STALE and outcome.stale_reason == "max_age_reached"


def test_slow_disk_read_checks_time_after_reading(setup, monkeypatch):
    identity, _, now, cache, _, _ = setup
    seed(setup, age=timedelta(hours=23))
    current_time = now
    real_read = cache.read

    def slow_read(identity):
        nonlocal current_time
        record = real_read(identity)
        current_time += timedelta(hours=2)
        return record

    monkeypatch.setattr(cache, "read", slow_read)
    service = CachedDailyBarsService(cache, clock=lambda: current_time)
    assert service.inspect(identity).state is CacheState.STALE


def test_actual_m1_provider_integrates_with_cache_using_artificial_transport(tmp_path, monkeypatch):
    """The payload is constructed, not a saved or newly fetched market response."""
    import json
    import subprocess
    from datetime import date

    from quantpilot.data.cache.bindings import akshare_identity
    from quantpilot.data.providers import akshare

    request = DailyBarsRequest(
        StockSymbol.parse("000001.SZ"), DateRange(date(2024, 1, 2), date(2024, 1, 2))
    )
    artificial = {
        "columns": list(akshare.REQUIRED_COLUMNS),
        "code": "000001",
        "market": 0,
        "records": [
            {
                "日期": "2024-01-02",
                "股票代码": "000001",
                "开盘": "10.00",
                "最高": "11.00",
                "最低": "9.00",
                "收盘": "10.50",
                "成交量": "12.34",
                "成交额": "12345.67",
            }
        ],
    }
    run = Mock(return_value=subprocess.CompletedProcess([], 0, json.dumps(artificial)))
    monkeypatch.setattr(akshare.subprocess, "run", run)
    identity = akshare_identity(request)
    cache = LocalDailyBarsCache(tmp_path)
    service = CachedDailyBarsService(cache, akshare.AkshareDailyBarsProvider())
    fresh = service.get(identity, mode=CacheMode.REFRESH, allow_network=True)
    assert fresh.record.result.bars[0].volume == 1234
    assert fresh.record.identity.provider_version == "1.20.37"
    replay = CachedDailyBarsService(LocalDailyBarsCache(tmp_path)).get(identity)
    assert replay.record == fresh.record and replay.origin == "cache"
    run.assert_called_once()
