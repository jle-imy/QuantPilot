"""Verify the public workbench's private-source and session boundaries offline."""

from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from streamlit.testing.v1 import AppTest

from quantpilot.errors import DataValidationError
from quantpilot.screener import daily_schedule, tushare_daily
from quantpilot.ui import app as ui_app
from quantpilot.ui import personal_pool, presets, rotation, tushare
from quantpilot.ui.mode import is_public_demo

_APP_FILE = str(Path(ui_app.__file__).resolve())


def _deny(*args: object, **kwargs: object) -> None:
    raise AssertionError("private service was reached from public mode")


def test_public_pages_do_not_resolve_local_services(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("QUANTPILOT_PUBLIC_DEMO", "1")
    monkeypatch.setenv("QUANTPILOT_PROJECT_ROOT", str(tmp_path / "pool"))
    monkeypatch.setenv("QUANTPILOT_WATCHLIST_DIR", str(tmp_path / "preferences"))
    monkeypatch.setattr(ui_app, "os", SimpleNamespace(environ=SimpleNamespace(get=_deny)))
    monkeypatch.setattr(ui_app, "read_cache_source", _deny)
    monkeypatch.setattr(personal_pool, "personal_store", _deny)
    monkeypatch.setattr(personal_pool, "synchronize_pool", _deny)
    monkeypatch.setattr(presets, "_path", _deny)
    monkeypatch.setattr(rotation, "_personal_histories", _deny)
    monkeypatch.setattr(tushare, "_TIMER", None)
    monkeypatch.setattr(tushare, "DailySchedule", _deny)
    monkeypatch.setattr(tushare_daily, "refresh_daily", _deny)

    app = AppTest.from_string("from quantpilot.ui.app import main\nmain()", default_timeout=40)
    app.run()
    assert app.radio(key="daily_source").value == "离线演示（免 Token）"
    assert len(app.get("plotly_chart")) == 4
    assert not app.error and not app.exception
    app.radio(key="daily_source").set_value("Tushare Pro").run()
    assert not app.error and not app.exception
    assert not app.checkbox

    app.sidebar.radio(key="workspace_page").set_value("行情图表").run()
    assert len(app.get("plotly_chart")) == 3
    app.sidebar.selectbox(key="source_mode").set_value("现有本地缓存（只读）").run()
    assert not app.error and not app.exception
    assert not any(field.key == "cache_root" for field in app.sidebar.text_input)

    app.sidebar.radio(key="workspace_page").set_value("自选股筛选").run()
    app.sidebar.selectbox(key="watch_fixture").set_value("AKShare 格式样本").run()
    assert not app.error and not app.exception
    app.radio(key="watch_source").set_value("本机私有股票池 SQLite").run()
    assert not app.error and not app.exception
    app.radio(key="watch_source").set_value("内置 20 股多风格样本池").run()
    assert not app.error and not app.exception
    assert app.selectbox(key="universe_code").value

    app.sidebar.radio(key="workspace_page").set_value("筛选复盘").run()
    assert not app.error and not app.exception
    assert app.selectbox(key="review_session").value

    app.sidebar.radio(key="workspace_page").set_value("组合选股与轮动回测").run()
    app.button(key="rot_run").click().run()
    assert not app.error and not app.exception
    assert len(app.get("plotly_chart")) == 3
    app.radio(key="rot_source").set_value("本机私有股票池 SQLite").run()
    assert not app.error and not app.exception
    assert not list(tmp_path.iterdir())


def test_mode_transition_discards_local_session_state(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QUANTPILOT_PUBLIC_DEMO", "0")
    monkeypatch.delenv("TUSHARE_TOKEN", raising=False)
    app = AppTest.from_file(_APP_FILE, default_timeout=40).run()
    local_values = {
        "_daily_source": "Tushare Pro",
        "_watch_draft": {"watch_symbols": "000001.SZ", "watch_threshold": "56437"},
        "_ts_history": object(),
        "_pool_sync_results": object(),
        "_analysis_session": object(),
        "_rotation_result": object(),
        "_csv_history": object(),
        "_single_stock_indicators": object(),
        "loaded_preset": object(),
        "preset_saved": "local preset",
    }
    for key, value in local_values.items():
        app.session_state[key] = value

    monkeypatch.setenv("QUANTPILOT_PUBLIC_DEMO", "1")
    app.run()
    assert not app.error and not app.exception
    assert app.radio(key="daily_source").value == "离线演示（免 Token）"
    for key, value in local_values.items():
        assert key not in app.session_state or app.session_state[key] != value
    app.sidebar.radio(key="workspace_page").set_value("自选股筛选").run()
    assert app.sidebar.text_input(key="watch_threshold").value == "1000"
    assert not any("local preset" in item.value for item in app.success)


def test_public_mode_retires_an_armed_worker_without_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    starts = []
    monkeypatch.setattr(
        daily_schedule,
        "Thread",
        lambda **kwargs: SimpleNamespace(start=lambda: starts.append(kwargs)),
    )
    monkeypatch.setattr(tushare_daily, "refresh_daily", _deny)
    monkeypatch.setenv("QUANTPILOT_PUBLIC_DEMO", "0")
    timer = daily_schedule.DailySchedule(available=lambda: not is_public_demo())
    timer.start("601398.SH", Decimal("1000"), manual_success=True)
    assert timer.state is not None and len(starts) == 1
    slot = timer.state.next_run
    (cancel,) = starts[0]["args"]

    monkeypatch.setenv("QUANTPILOT_PUBLIC_DEMO", "1")
    timer._run_due(slot, cancel)
    assert cancel.is_set()
    assert timer.state is None
    with pytest.raises(DataValidationError, match="已禁用定时更新"):
        timer.start("601398.SH", Decimal("1000"), manual_success=True)
    assert len(starts) == 1
