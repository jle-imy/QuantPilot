"""Offline Streamlit integration tests against real calculations and temporary caches."""

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from quantpilot import analysis_view
from quantpilot.data.cache import service as cache_service
from quantpilot.data.cache.bindings import synthetic_identity
from quantpilot.data.cache.models import CacheRecord
from quantpilot.data.cache.store import LocalDailyBarsCache
from quantpilot.data.contracts import (
    DailyBarsRequest,
    DailyBarsResult,
    DateRange,
    StockSymbol,
)
from quantpilot.data.synthetic import SyntheticDailyBarsProvider
from quantpilot.indicators.contracts import (
    IndicatorRequest,
    IndicatorResult,
    InputProvenance,
)
from quantpilot.ui import app as ui_app

APP = Path(ui_app.__file__).resolve()


@pytest.fixture
def calculation_calls(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    calls: list[int] = []
    calculate = analysis_view.calculate_many

    def tracked(
        data: DailyBarsResult,
        requests: tuple[IndicatorRequest, ...],
        *,
        provenance: InputProvenance | None = None,
    ) -> tuple[IndicatorResult, ...]:
        calls.append(1)
        return calculate(data, requests, provenance=provenance)

    monkeypatch.setattr(analysis_view, "calculate_many", tracked)
    return calls


def _app(calculation_calls: list[int] | None = None) -> AppTest:
    app = AppTest.from_file(str(APP), default_timeout=30).run()
    if calculation_calls is not None:
        calculation_calls.clear()
    app.sidebar.radio(key="workspace_page").set_value("行情图表").run()
    assert not app.exception
    return app


def _cache(app: AppTest, root: Path) -> AppTest:
    app.selectbox(key="source_mode").set_value("现有本地缓存（只读）").run()
    app.text_input(key="history_start").set_value("2024-01-02")
    app.text_input(key="history_end").set_value("2024-01-05")
    app.text_input(key="cache_root").set_value(str(root))
    app.text_input(key="cache_symbol").set_value("600000.SH")
    app.run()
    assert not app.exception
    return app


def _record(root: Path, *, old: bool = False) -> CacheRecord:
    request = DailyBarsRequest(
        StockSymbol.parse("600000.SH"), DateRange(date(2024, 1, 2), date(2024, 1, 5))
    )
    return LocalDailyBarsCache(root).write(
        synthetic_identity(request),
        SyntheticDailyBarsProvider().fetch_daily(request),
        datetime.now(UTC) - timedelta(days=2 if old else 0),
        refresh_reason="synthetic-ui-test",
        expected_revision=None,
    )


def _charts(app: AppTest) -> int:
    return len(app.get("plotly_chart"))


def test_chart_workspace_has_full_history_and_three_charts() -> None:
    app = _app()
    assert _charts(app) == 3
    view = app.session_state["_analysis_view"]
    assert len(view.source.data.bars) == 120
    assert len(view.indicators) == 4
    assert len(app.dataframe) == 1
    assert any("合成数据" in value.value for value in app.caption)
    assert any("MACD" in value.value for value in app.subheader)


def test_display_controls_and_rerun_reuse_full_calculation(calculation_calls: list[int]) -> None:
    app = _app(calculation_calls)
    view = app.session_state["_analysis_view"]
    app.checkbox(key="show_ma").uncheck().run()
    assert app.session_state["_analysis_view"] == view
    app.checkbox(key="show_ema").uncheck().run()
    assert app.session_state["_analysis_view"] == view
    app.text_input(key="display_start").set_value("2024-08-01").run()
    assert app.session_state["_analysis_view"] == view
    assert len(app.dataframe[0].value) < 120
    assert len(view.source.data.bars) == 120
    app.run()
    assert app.session_state["_analysis_view"] == view
    app.text_input(key="display_start").set_value("2025-01-01")
    app.text_input(key="display_end").set_value("2025-01-31").run()
    assert _charts(app) == 3
    assert app.dataframe[0].value.empty
    assert app.session_state["_analysis_view"] == view
    assert len(calculation_calls) == 1
    assert any("显示范围没有观测记录" in item.value for item in app.info)


@pytest.mark.parametrize("sample", ["trend", "flat"])
def test_sample_switch_isolates_source(sample: str) -> None:
    app = _app()
    original = app.session_state["_analysis_view"]
    app.selectbox(key="demo_sample").set_value(sample).run()
    changed = app.session_state["_analysis_view"]
    assert changed is not original
    assert changed.source.data.request.symbol != original.source.data.request.symbol
    assert len(changed.source.data.bars) == 120
    assert _charts(app) == 3


def test_parameter_submission_and_seed_invalidate_calculation(calculation_calls: list[int]) -> None:
    app = _app(calculation_calls)
    original = app.session_state["_analysis_view"]
    app.number_input(key="ma_window").set_value(7)
    app.selectbox(key="ema_seed").set_value("sma")
    app.selectbox(key="macd_seed").set_value("sma")
    # Form edits stay in the browser until submission; an AppTest run here would
    # synthesize an unrelated server rerun and discard its unsent widget draft.
    assert app.session_state["_analysis_view"] == original
    assert len(calculation_calls) == 1
    app.button[0].click().run()
    changed = app.session_state["_analysis_view"]
    assert changed is not original
    assert changed.indicators[0].request.parameters.window == 7
    assert changed.indicators[1].series[0].warmup_count == 11
    assert changed.indicators[2].series[-1].warmup_count == 33
    assert len(calculation_calls) == 2
    app.number_input(key="macd_fast").set_value(30)
    app.button[0].click().run()
    assert app.error
    assert not app.exception
    assert _charts(app) == 0
    assert "_analysis_view" not in app.session_state
    app.number_input(key="macd_slow").set_value(40)
    app.button[0].click().run()
    assert _charts(app) == 3


@pytest.mark.parametrize("invalid", ["not-a-date", "20240101", "2025-01-01"])
def test_invalid_dates_do_not_leave_old_charts(invalid: str) -> None:
    app = _app()
    app.text_input(key="history_start").set_value(invalid).run()
    assert app.error
    assert not app.exception
    assert _charts(app) == 0
    assert "_analysis_view" not in app.session_state


def test_calculation_history_change_recomputes_and_empty_history_is_explicit(
    calculation_calls: list[int],
) -> None:
    app = _app(calculation_calls)
    app.text_input(key="history_start").set_value("2024-08-01").run()
    assert len(calculation_calls) == 2
    view = app.session_state["_analysis_view"]
    assert len(view.source.data.bars) == 13
    assert app.text_input(key="display_start").value == "2024-08-01"
    assert view.indicators[0].series[0].warmup_count == 4
    app.text_input(key="history_start").set_value("2025-01-01")
    app.text_input(key="history_end").set_value("2025-01-31").run()
    assert len(calculation_calls) == 3
    assert _charts(app) == 3
    assert app.dataframe[0].value.empty
    assert any("完整计算历史没有观测记录" in item.value for item in app.info)


def test_input_error_recovery_keeps_submitted_parameters() -> None:
    app = _app()
    app.number_input(key="ma_window").set_value(7)
    app.button[0].click().run()
    app.text_input(key="history_start").set_value("invalid").run()
    assert app.error
    assert app.number_input(key="ma_window").value == 7
    app.text_input(key="history_start").set_value("2024-01-01").run()
    assert not app.error
    assert _charts(app) == 3
    assert app.number_input(key="ma_window").value == 7
    assert app.session_state["_analysis_view"].indicators[0].request.parameters.window == 7


def test_cache_miss_is_empty_and_does_not_create_root(tmp_path: Path) -> None:
    root = tmp_path / "absent"
    app = _cache(_app(), root)
    assert _charts(app) == 0
    assert any("MISS" in item.value for item in app.info)
    assert not root.exists()
    assert "_analysis_view" not in app.session_state


def test_cache_hit_readonly_and_source_isolation(
    tmp_path: Path, calculation_calls: list[int]
) -> None:
    record = _record(tmp_path)
    before = {path.name: path.read_bytes() for path in tmp_path.iterdir()}
    app = _cache(_app(calculation_calls), tmp_path)
    assert _charts(app) == 3
    view = app.session_state["_analysis_view"]
    assert view.source.provenance.revision == record.revision
    app.run()
    assert app.session_state["_analysis_view"] == view
    assert len(calculation_calls) == 2
    app.text_input(key="cache_symbol").set_value("000001.SZ").run()
    assert _charts(app) == 0
    app.text_input(key="cache_symbol").set_value("600000.SH")
    app.selectbox(key="cache_provider").set_value("akshare-eastmoney").run()
    assert _charts(app) == 0
    assert any("使用条件" in item.value for item in app.info)
    app.checkbox(key="cache_terms").check().run()
    assert _charts(app) == 0
    assert any("MISS" in item.value for item in app.info)
    assert before == {path.name: path.read_bytes() for path in tmp_path.iterdir()}


def test_stale_requires_explicit_opt_in_and_persistent_warning(tmp_path: Path) -> None:
    _record(tmp_path, old=True)
    app = _cache(_app(), tmp_path)
    assert _charts(app) == 0
    assert any("STALE" in item.value for item in app.warning)
    app.checkbox(key="allow_stale").check().run()
    assert _charts(app) == 3
    assert any("STALE" in item.value for item in app.warning)
    app.checkbox(key="show_ma").uncheck().run()
    assert any("STALE" in item.value for item in app.warning)
    app.checkbox(key="allow_stale").uncheck().run()
    assert _charts(app) == 0


def test_corrupt_cache_reread_replaces_previous_view_with_error(tmp_path: Path) -> None:
    record = _record(tmp_path)
    app = _cache(_app(), tmp_path)
    assert _charts(app) == 3
    target = tmp_path / f"{record.identity.key}.json"
    target.write_text("corrupt", encoding="utf-8")
    app.run()
    assert _charts(app) == 0
    assert any("CORRUPT" in item.value for item in app.error)
    assert "_analysis_view" not in app.session_state
    assert target.read_text(encoding="utf-8") == "corrupt"


def test_invalid_cache_identity_and_relative_path_are_friendly(tmp_path: Path) -> None:
    app = _cache(_app(), tmp_path)
    app.text_input(key="cache_symbol").set_value("invalid").run()
    assert app.error
    assert _charts(app) == 0
    assert not app.exception
    app.text_input(key="cache_root").set_value("relative").run()
    assert any("绝对路径" in item.value for item in app.error)


def test_cache_revision_reread_invalidates_previous_result(tmp_path: Path) -> None:
    record = _record(tmp_path)
    app = _cache(_app(), tmp_path)
    before = app.session_state["_analysis_view"]
    revised = LocalDailyBarsCache(tmp_path).write(
        record.identity,
        record.result,
        datetime.now(UTC),
        refresh_reason="synthetic-test-revision",
        expected_revision=record.revision,
    )
    app.run()
    current = app.session_state["_analysis_view"]
    assert current is not before
    assert current.source.provenance.revision == revised.revision
    assert current.indicators[0].input_metadata.provenance.revision == revised.revision


def test_cache_freshness_is_rechecked_each_rerun(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _record(tmp_path)
    app = _cache(_app(), tmp_path)
    assert _charts(app) == 3

    class LaterDateTime(datetime):
        @classmethod
        def now(cls, tz: object = None) -> datetime:
            return datetime.now(UTC) + timedelta(days=2)

    monkeypatch.setattr(cache_service, "datetime", LaterDateTime)
    app.run()
    assert _charts(app) == 0
    assert any("STALE" in item.value for item in app.warning)


def test_incompatible_and_unavailable_are_explicit_errors(tmp_path: Path) -> None:
    record = _record(tmp_path)
    target = tmp_path / f"{record.identity.key}.json"
    payload = json.loads(target.read_bytes())
    payload["schema_version"] = 99
    target.write_text(json.dumps(payload), encoding="utf-8")
    app = _cache(_app(), tmp_path)
    assert _charts(app) == 0
    assert any("INCOMPATIBLE" in item.value for item in app.error)
    file_root = tmp_path / "not-a-directory"
    file_root.write_text("synthetic test", encoding="utf-8")
    app.text_input(key="cache_root").set_value(str(file_root)).run()
    assert _charts(app) == 0
    assert any("UNAVAILABLE" in item.value for item in app.error)
