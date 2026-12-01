"""Full-history application boundaries, exact provenance and read-only disk integration."""

import json
import subprocess
import sys
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, localcontext

import pytest

import quantpilot.analysis_view as application
from quantpilot.analysis_view import (
    AnalysisSession,
    AnalysisSource,
    AnalysisView,
    build_view,
    demo_source,
    read_cache_source,
    validate_view,
)
from quantpilot.data import DailyBarsRequest, DateRange, StockSymbol, SyntheticDailyBarsProvider
from quantpilot.data.cache.bindings import synthetic_identity
from quantpilot.data.cache.models import CacheState
from quantpilot.data.cache.store import LocalDailyBarsCache
from quantpilot.data.quality import assess_quality
from quantpilot.errors import DataValidationError
from quantpilot.indicators.contracts import (
    EMAParameters,
    IndicatorName,
    IndicatorRequest,
    InputProvenance,
)

REQUESTS = (IndicatorRequest(IndicatorName.EMA, EMAParameters(12)),)


@pytest.mark.parametrize("sample", ["wave", "trend", "flat"])
def test_demo_deterministic_isolated_and_valid(sample):
    source = demo_source(sample)
    assert source == demo_source(sample)
    assert len(source.data.bars) == 120
    assert source.data.is_synthetic and source.data.provider == f"synthetic-demo-{sample}-v1"
    assert source.provenance == InputProvenance() and source.cache_state is None
    assert source.data.bars[0].trade_date == date(2024, 1, 1)
    assert source.data.bars[-1].trade_date == date(2024, 8, 26)
    assert all(b.amount is None for b in source.data.bars)
    with localcontext() as ctx:
        ctx.prec = 1
        assert demo_source(sample) == source
    assert assess_quality(source.data).row_count == 120


def test_original_fixture_unchanged_and_demo_empty_history():
    request = DailyBarsRequest(
        StockSymbol.parse("600000.SH"), DateRange(date(2024, 1, 2), date(2024, 1, 5))
    )
    assert len(SyntheticDailyBarsProvider().fetch_daily(request).bars) == 3
    source = demo_source(history=DateRange(date(2030, 1, 1), date(2030, 1, 2)))
    view = build_view(source, REQUESTS)
    assert view.quality.row_count == 0 and view.indicators[0].dates == ()


@pytest.mark.parametrize("sample", ["", "real", 0, None])
def test_bad_demo_rejected(sample):
    with pytest.raises(DataValidationError):
        demo_source(sample)


def test_session_reuses_math_only_for_exact_identity_and_parameters(monkeypatch):
    actual = application.calculate_many
    calls = []

    def tracked(*args, **kwargs):
        calls.append(args)
        return actual(*args, **kwargs)

    monkeypatch.setattr(application, "calculate_many", tracked)
    session = AnalysisSession()
    source = demo_source()
    original = session.resolve(source, REQUESTS)
    replay = session.resolve(demo_source(), REQUESTS)
    assert replay == original and len(calls) == 1
    session.resolve(demo_source("trend"), REQUESTS)
    assert len(calls) == 2
    session.resolve(source, (IndicatorRequest(IndicatorName.EMA, EMAParameters(3)),))
    assert len(calls) == 3
    # Equal Decimal values but different original text alter the input hash.
    scaled = replace(
        source.data,
        bars=tuple(replace(b, close=b.close.quantize(Decimal(".000"))) for b in source.data.bars),
    )
    session.resolve(AnalysisSource(scaled), REQUESTS)
    assert len(calls) == 4
    p = InputProvenance("revision-one", "a" * 64, datetime(2026, 1, 1, tzinfo=UTC))
    cached = AnalysisSource(source.data, p, CacheState.HIT)
    first = session.resolve(cached, REQUESTS)
    stale = session.resolve(
        replace(cached, cache_state=CacheState.STALE, stale_reason="max_age_reached"), REQUESTS
    )
    assert len(calls) == 5
    assert stale.indicators == first.indicators and stale.source.cache_state is CacheState.STALE
    session.resolve(replace(cached, provenance=replace(p, revision="revision-two")), REQUESTS)
    assert len(calls) == 6


@pytest.mark.parametrize("change", ["provider", "symbol", "scale", "dates", "revision", "quality"])
def test_view_rejects_mixed_sources_or_dates(change):
    source = demo_source()
    view = build_view(source, REQUESTS)
    if change == "provider":
        source = replace(source, data=replace(source.data, provider="another-source"))
    elif change == "symbol":
        symbol = StockSymbol.parse("000000.SZ")
        data = replace(
            source.data,
            request=replace(source.data.request, symbol=symbol),
            bars=tuple(replace(b, symbol=symbol) for b in source.data.bars),
        )
        source = replace(source, data=data)
    elif change == "scale":
        source = replace(
            source,
            data=replace(
                source.data,
                bars=tuple(
                    replace(b, close=b.close.quantize(Decimal(".000"))) for b in source.data.bars
                ),
            ),
        )
    elif change == "dates":
        source = replace(source, data=replace(source.data, bars=source.data.bars[1:]))
    elif change == "revision":
        source = replace(source, provenance=InputProvenance("changed"))
    quality = (
        replace(view.quality, row_count=1) if change == "quality" else assess_quality(source.data)
    )
    with pytest.raises(DataValidationError):
        AnalysisView(source, view.indicators, quality)


def test_validation_rejects_tampered_nested_data_duplicates_and_status():
    view = build_view(demo_source(), REQUESTS)
    object.__setattr__(view.source.data.bars[0], "close", Decimal("-1"))
    with pytest.raises(DataValidationError):
        validate_view(view)
    with pytest.raises(DataValidationError):
        build_view(demo_source(), REQUESTS + REQUESTS)
    with pytest.raises(DataValidationError):
        replace(demo_source(), cache_state=CacheState.HIT)
    with pytest.raises(DataValidationError):
        replace(demo_source(), cache_state=CacheState.MISS)


@pytest.fixture
def cached(tmp_path):
    request = DailyBarsRequest(
        StockSymbol.parse("600000.SH"), DateRange(date(2024, 1, 2), date(2024, 1, 5))
    )
    data = SyntheticDailyBarsProvider().fetch_daily(request)
    identity = synthetic_identity(request)
    cache = LocalDailyBarsCache(tmp_path / "cache")
    return identity, data, cache


def snapshot(root):
    return {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in root.iterdir()}


@pytest.mark.parametrize(
    "age,allow,expected",
    [
        (0, False, CacheState.HIT),
        (2, False, CacheState.STALE),
        (2, True, CacheState.STALE),
        (-2, True, CacheState.STALE),
    ],
)
def test_cache_freshness_and_provenance_read_only(cached, age, allow, expected):
    identity, data, cache = cached
    record = cache.write(
        identity,
        data,
        datetime.now(UTC) - timedelta(days=age),
        refresh_reason="synthetic-test",
        expected_revision=None,
    )
    before = snapshot(cache.root)
    result = read_cache_source(cache.root, identity, allow_stale=allow)
    assert result.state is expected
    if expected is CacheState.HIT or allow:
        assert result.source.provenance.revision == record.revision
        assert result.source.provenance.source_content_hash == record.content_hash
        assert result.source.provenance.observed_at == record.observed_at
        assert (
            build_view(result.source, REQUESTS).indicators[0].input_metadata.provenance
            == result.source.provenance
        )
    else:
        assert result.source is None
    assert snapshot(cache.root) == before


def test_miss_no_directory_and_no_provider(cached, monkeypatch):
    identity, _, cache = cached

    def forbidden(*args, **kwargs):
        raise AssertionError("provider must never be called")

    monkeypatch.setattr(SyntheticDailyBarsProvider, "fetch_daily", forbidden)
    result = read_cache_source(cache.root, identity)
    assert result.state is CacheState.MISS and result.source is None
    assert not cache.root.exists()


@pytest.mark.parametrize(
    "corruption,state", [("broken", CacheState.CORRUPT), ("version", CacheState.INCOMPATIBLE)]
)
def test_bad_cache_not_deleted_or_refreshed(cached, corruption, state):
    identity, data, cache = cached
    cache.write(identity, data, datetime.now(UTC), refresh_reason="test", expected_revision=None)
    path = next(cache.root.glob("*.json"))
    if corruption == "version":
        content = json.loads(path.read_text())
        content["schema_version"] = 999
        path.write_text(json.dumps(content))
    else:
        path.write_text("{broken")
    before = snapshot(cache.root)
    result = read_cache_source(cache.root, identity, allow_stale=True)
    assert result.state is state and result.source is None
    assert snapshot(cache.root) == before


def test_core_import_and_demo_have_no_ui_network_or_file_mutation(tmp_path):
    code = """
import sys
def audit(event,args):
    if event.startswith('socket.') or event in ('os.mkdir','os.remove','os.rename'):
        raise AssertionError(event)
sys.addaudithook(audit)
from quantpilot.analysis_view import demo_source,build_view
from quantpilot.indicators.contracts import IndicatorRequest,IndicatorName,MAParameters
build_view(demo_source(),(IndicatorRequest(IndicatorName.MA,MAParameters(5)),))
assert not {'streamlit','plotly','akshare','pandas','numpy'}.intersection(sys.modules)
"""
    completed = subprocess.run(
        [sys.executable, "-I", "-B", "-c", code], cwd=tmp_path, capture_output=True, text=True
    )
    assert completed.returncode == 0, completed.stderr
    assert list(tmp_path.iterdir()) == []


def test_launcher_local_configuration_and_missing_dependencies(monkeypatch, capsys):
    from quantpilot.ui.launcher import main, streamlit_command

    command = streamlit_command(8765)
    assert "--server.address=127.0.0.1" in command
    assert "--browser.gatherUsageStats=false" in command
    assert "--server.enableXsrfProtection=true" in command
    assert "--server.port=8765" in command
    for port in (True, 0, 65536, "8501"):
        with pytest.raises(ValueError):
            streamlit_command(port)
    monkeypatch.setattr("importlib.util.find_spec", lambda name: None)
    assert main([]) == 2
    assert "requirements-ui.lock" in capsys.readouterr().err
