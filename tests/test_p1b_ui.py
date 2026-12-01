"""Exercise the complete rotation research flow with synthetic observations only."""

import json
from datetime import UTC, datetime
from pathlib import Path

from pytest import MonkeyPatch
from streamlit.testing.v1 import AppTest

from quantpilot.screener.personal_store import PersonalPoolStore
from quantpilot.screener.service import DailyHistory
from quantpilot.screener.synthetic_universe import synthetic_universe
from quantpilot.ui import app as ui_app

_APP = str(Path(ui_app.__file__).resolve())
_PAGE = "组合选股与轮动回测"
_PERSONAL = "本机私有股票池 SQLite"
_EQUAL_WEIGHT = "池内等权买入持有"


def _workbench(tmp_path: Path, monkeypatch: MonkeyPatch) -> tuple[AppTest, PersonalPoolStore]:
    monkeypatch.delenv("TUSHARE_TOKEN", raising=False)
    monkeypatch.setenv("QUANTPILOT_PROJECT_ROOT", str(tmp_path))
    store = PersonalPoolStore(tmp_path / "data" / "personal" / "market.sqlite3")
    app = AppTest.from_file(_APP, default_timeout=30).run()
    assert not app.exception
    assert app.sidebar.radio(key="workspace_page").value == "单股日线筛选"
    assert app.radio(key="daily_source").value == "离线演示（免 Token）"
    assert app.sidebar.radio(key="workspace_page").options[-1] == _PAGE
    app.sidebar.radio(key="workspace_page").set_value(_PAGE).run()
    assert not app.exception and not app.error
    return app, store


def _charts(app: AppTest) -> list[dict]:
    return [json.loads(item.proto.spec) for item in app.get("plotly_chart")]


def test_synthetic_snapshot_and_rotation_keep_exact_values(tmp_path, monkeypatch):
    app, store = _workbench(tmp_path, monkeypatch)
    assert [tab.label for tab in app.tabs] == ["横截面多因子选股快照", "多股轮动回测与 Alpha 归因"]
    snapshots = [item.value for item in app.dataframe if "ROC" in item.value.columns]
    assert len(snapshots) == 1 and len(snapshots[0]) == 20
    assert (snapshots[0]["状态"] == "入选 Top-K").sum() == 3
    assert all(isinstance(close, str) for close in snapshots[0]["收盘"])

    app.number_input(key="rot_top_k").set_value(2)
    app.checkbox(key="rot_limits").uncheck()
    app.button(key="rot_run").click().run()
    assert not app.exception and not app.error
    nav, excess, monthly = _charts(app)
    assert [trace["name"] for trace in nav["data"]] == ["轮动策略", "同源合成宽基"]
    assert all(trace["y"][0] == 1.0 and trace["customdata"][0] == "1" for trace in nav["data"])
    assert excess["data"][0]["y"][0] == 0.0
    assert excess["data"][0]["customdata"][0] == "0%"
    assert monthly["data"][0]["type"] == "heatmap"
    assert any("成交股数" in item.value for item in app.dataframe)
    assert any("目标持股" in item.value for item in app.dataframe)
    assert any("成交名义额（元）" in item.value for item in app.dataframe)
    assert {"累计超额", "年化超额", "信息比率 IR", "累计双边换手率"} <= {
        metric.label for metric in app.metric
    }
    assert not app.session_state["_rotation_result"][0][3].enforce_price_limits

    app.text_input(key="rot_cash").set_value("0.01").run()
    assert not _charts(app)
    app.button(key="rot_run").click().run()
    assert not app.exception and not app.error
    rejects = next(item.value for item in app.dataframe if "未成交原因" in item.value)
    assert "开盘资金不足一手" in rejects["未成交原因"].values
    assert not any("成交股数" in item.value for item in app.dataframe)
    assert not store.path.parent.exists()


def test_private_pool_requires_two_stocks_and_preserves_sqlite(tmp_path, monkeypatch):
    app, store = _workbench(tmp_path, monkeypatch)
    app.radio(key="rot_source").set_value(_PERSONAL).run()
    assert any("2 只" in row.value for row in app.info)
    assert not store.path.parent.exists()

    first, late = (member.history for member in synthetic_universe().members[:2])
    a = DailyHistory(first.code, first.rows[:35])
    b = DailyHistory(late.code, late.rows[1:35])
    received = datetime(2025, 1, 1, tzinfo=UTC)
    store.append(a, "csv_import", received)
    app.run()
    assert any("2 只" in row.value for row in app.info)
    store.append(b, "csv_import", received)
    before = store.path.read_bytes()
    app.run()
    assert not app.exception and not app.error
    assert app.selectbox(key="rot_benchmark").options == [_EQUAL_WEIGHT, a.code]
    rows = next(item.value for item in app.dataframe if "ROC" in item.value)
    assert set(rows["代码"]) == {a.code, b.code}
    app.selectbox(key="rot_benchmark").set_value(a.code)
    app.button(key="rot_run").click().run()
    assert not app.exception and not app.error
    assert _charts(app)[0]["data"][1]["name"] == a.code
    assert store.path.read_bytes() == before

    app.radio(key="rot_source").set_value("内置 20 股多风格样本池（免 Token）").run()
    assert not _charts(app)
    assert not app.exception and not app.error
    assert store.path.read_bytes() == before
