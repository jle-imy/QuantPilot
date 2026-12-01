from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

import pytest

from quantpilot.analysis_view import build_view
from quantpilot.data.contracts import Adjustment, DailyBarsRequest, DateRange, StockSymbol
from quantpilot.data.providers.akshare import RawDailyBars
from quantpilot.errors import DataFetchError, DataValidationError
from quantpilot.indicators.contracts import IndicatorName, IndicatorRequest, MAParameters
from quantpilot.screener.akshare_fixture import _fixture_result, _response, make_akshare_fixture
from quantpilot.screener.comparison import compare_times
from quantpilot.screener.inputs import AKSHARE_FIXTURE_SOURCE_ID
from quantpilot.screener.service import ScreenStatus, screen_pool
from quantpilot.screener.synthetic import DEMO_CUTOFF, DEMO_SCREEN_DATE
from quantpilot.screener.workspace import detail_source
from quantpilot.ui.charts import detail_rows


def test_typed_response_and_empty_identity_are_checked_before_use() -> None:
    sh = StockSymbol.parse("600000.SH")
    request = DailyBarsRequest(sh, DateRange(DEMO_SCREEN_DATE, DEMO_SCREEN_DATE))
    raw = _response(sh, ())
    assert raw.is_synthetic and _fixture_result(request, raw).bars == ()
    for bad in (
        replace(raw, source_code="000001"),
        replace(raw, source_market=0),
        replace(raw, columns=("日期",)),
    ):
        with pytest.raises(DataValidationError):
            _fixture_result(request, bad)
    with pytest.raises(DataFetchError):
        _fixture_result(replace(request, adjustment=Adjustment.QFQ), raw)
    unlabelled = RawDailyBars(raw.columns, raw.records, raw.source_code, raw.source_market)
    with pytest.raises(DataValidationError, match="explicitly synthetic"):
        _fixture_result(request, unlabelled)  # type: ignore[arg-type]


def test_rows_receipts_versions_screen_and_chart_share_the_same_synthetic_source() -> None:
    pool = make_akshare_fixture()
    day, early = DEMO_SCREEN_DATE, DEMO_CUTOFF
    late = early + timedelta(hours=1)
    first = screen_pool(pool, day, early, Decimal(1000))
    short, sh, empty = first.results
    assert first.to_dict()["source_id"] == AKSHARE_FIXTURE_SOURCE_ID
    assert first.to_dict()["is_synthetic"] is True
    assert short.observation_count == 19 and short.reasons == ("insufficient_history",)
    assert not empty.input_versions and empty.reasons == ("no_bar_at_cutoff",)
    assert (sh.close, sh.sma20, sh.median_amount_cny) == (12, Decimal("10.1"), 1000)
    assert sh.status == ScreenStatus.SELECTED
    diff = compare_times(pool, sh.symbol, day, early, day, late, Decimal(1000))
    assert not diff.arrivals and len(diff.revisions) == 1
    ((old, new),) = diff.revisions
    assert new.snapshot.supersedes == old.snapshot.snapshot_id
    assert (diff.later.close, diff.later.sma20, diff.later.reasons) == (
        8,
        Decimal("9.9"),
        ("close_not_above_sma20",),
    )
    assert screen_pool(pool, day, early, Decimal(1000)) == first
    source = detail_source(pool, sh.symbol, day, late)
    assert source.data.is_synthetic and source.data.provider == pool.source_id
    assert source.data.request.adjustment is Adjustment.NONE
    view = build_view(source, (IndicatorRequest(IndicatorName.MA, MAParameters(20)),))
    row = detail_rows(view)[-1]
    assert Decimal(row["close"]) == 8 and Decimal(row["ma.ma"]) == Decimal("9.9")
    assert row["volume"] == "125" and Decimal(row["amount"]) == 1000
    assert not detail_source(
        pool, short.symbol, day - timedelta(days=2), early - timedelta(days=2)
    ).data.bars
    assert not detail_source(pool, short.symbol, day, early - timedelta(minutes=1)).data.bars
    assert (
        new.snapshot.evidence.received_at
        < new.snapshot.evidence.available_at
        < new.snapshot.sealed_at
    )
