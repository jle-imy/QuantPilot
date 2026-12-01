from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from quantpilot.errors import DataValidationError
from quantpilot.screener.preferences import WatchlistPreset, load_presets, save_preset
from quantpilot.screener.synthetic import DEMO_CUTOFF, DEMO_SCREEN_DATE
from quantpilot.ui import app as ui_app


def test_store_preserves_other_names_and_rejects_stale_edits(tmp_path: Path) -> None:
    path = tmp_path / "settings" / "watchlists.sqlite3"
    original = WatchlistPreset("观察", ("000005.SZ",), DEMO_SCREEN_DATE, DEMO_CUTOFF, Decimal(1000))
    assert load_presets(path) == () and not path.parent.exists()
    save_preset(path, original, None)
    other = replace(original, name="盘后")
    save_preset(path, other, None)
    updated = replace(original, threshold=Decimal("1000.10"))
    save_preset(path, updated, original)
    with pytest.raises(DataValidationError, match="变化"):
        save_preset(path, original, original)
    assert set(load_presets(path)) == {updated, other}
    path.write_bytes(b"damaged")
    with pytest.raises(DataValidationError, match="无法读取"):
        load_presets(path)


def test_named_list_survives_new_session_and_preserves_filter_on_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("QUANTPILOT_WATCHLIST_DIR", str(tmp_path))

    def start() -> AppTest:
        at = AppTest.from_file(str(Path(ui_app.__file__).resolve()), default_timeout=40).run()
        return at.sidebar.radio(key="workspace_page").set_value("自选股筛选").run()

    app = start()
    raw = "000005，000005.sz，600519.SH，000004.SZ"
    app.sidebar.text_area(key="watch_symbols").set_value(raw + ",bad").run()
    assert "非法代码" in app.warning[0].value and any("重复" in c.value for c in app.caption)
    assert len([b for b in app.button if (b.key or "").startswith("watch_open_")]) == 2
    app.sidebar.text_area(key="watch_symbols").set_value(raw)
    app.sidebar.text_input(key="watch_threshold").set_value("1100").run()
    app.sidebar.text_input(key="preset_name").set_value("买入前研究")
    app.sidebar.button(key="preset_save").click().run()
    assert not app.exception and not app.error
    (stored,) = load_presets(tmp_path / "watchlists.sqlite3")
    assert stored.codes == ("000005.SZ", "600519.SH", "000004.SZ")
    other = start()
    next(b for b in other.sidebar.button if b.label == "载入名单和参数").click().run()
    assert not other.exception and other.sidebar.text_input(key="watch_threshold").value == "1100"
    assert other.sidebar.text_area(key="watch_symbols").value.split("，") == list(stored.codes)
    other.radio(key="watch_filter").set_value("不可判断").run()
    other.button(key="watch_open_000005.SZ").click().run()
    other.button(key="watch_back").click().run()
    assert other.radio(key="watch_filter").value == "不可判断"
    assert other.button(key="watch_open_000005.SZ")
    other.sidebar.text_area(key="watch_symbols").set_value("").run()
    assert any("请输入" in i.value for i in other.info)


def test_save_failure_visible(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    regular = tmp_path / "file"
    regular.write_text("occupied", encoding="utf8")
    monkeypatch.setenv("QUANTPILOT_WATCHLIST_DIR", str(regular))
    app = AppTest.from_file(str(Path(ui_app.__file__).resolve()), default_timeout=40).run()
    app.sidebar.radio(key="workspace_page").set_value("自选股筛选").run()
    app.sidebar.text_input(key="preset_name").set_value("测试")
    app.sidebar.button(key="preset_save").click().run()
    assert not app.exception and any("保存失败" in e.value for e in app.error)
    assert regular.read_text(encoding="utf8") == "occupied"


def test_return_from_review_restores_unsaved_draft_and_current_stock() -> None:
    app = AppTest.from_file(str(Path(ui_app.__file__).resolve()), default_timeout=40).run()
    page = "workspace_page"
    app.sidebar.radio(key=page).set_value("自选股筛选").run()
    codes = "000005.SZ，000004.SZ"
    app.sidebar.text_area(key="watch_symbols").set_value(codes)
    app.sidebar.text_input(key="watch_threshold").set_value("1234").run()
    app.radio(key="watch_filter").set_value("不可判断").run()
    app.button(key="watch_open_000005.SZ").click().run()
    app.sidebar.radio(key=page).set_value("筛选复盘").run()
    app.selectbox(key="review_horizon").set_value(20).run()
    app.sidebar.radio(key=page).set_value("自选股筛选").run()
    assert not app.exception
    assert app.sidebar.text_area(key="watch_symbols").value == codes
    assert app.radio(key="watch_filter").value == "不可判断"
    assert app.sidebar.text_input(key="watch_threshold").value == "1234"
    assert any(heading.value == "000005.SZ" for heading in app.subheader)
