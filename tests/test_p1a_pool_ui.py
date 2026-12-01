"""Exercise explicit persistence, synchronization and historical views in the production UI."""

import json
from datetime import date, timedelta
from pathlib import Path

from pytest import MonkeyPatch
from streamlit.testing.v1 import AppTest

from quantpilot.screener import tushare_daily
from quantpilot.screener.personal_store import PersonalPoolStore
from quantpilot.ui import app as ui_app

_APP = Path(ui_app.__file__).resolve()
_POOL_SOURCE = "本机私有股票池 SQLite"
_SAMPLE_SOURCE = "内置 20 股多风格样本池"
_CSV_SYMBOL = "000001.SZ"
_TS_SYMBOL = "601398.SH"
_FIRST = date(2025, 1, 6)
_CSV_COUNT = 24


def _offline_store(tmp_path: Path, monkeypatch: MonkeyPatch) -> PersonalPoolStore:
    monkeypatch.setenv("QUANTPILOT_PROJECT_ROOT", str(tmp_path))
    monkeypatch.delenv("TUSHARE_TOKEN", raising=False)

    def unexpected_request(_body: bytes) -> bytes:
        raise AssertionError("Tushare request without an explicit test transport")

    monkeypatch.setattr(tushare_daily, "_post", unexpected_request)
    return PersonalPoolStore(tmp_path / "data" / "personal" / "market.sqlite3")


def _watch(app: AppTest, source: str) -> None:
    app.sidebar.radio(key="workspace_page").set_value("自选股筛选").run()
    app.radio(key="watch_source").set_value(source).run()
    assert not app.exception and not app.error


def _upload_complete_csv(app: AppTest) -> None:
    app.sidebar.radio(key="workspace_page").set_value("单股日线筛选").run()
    app.radio(key="daily_source").set_value("日线 CSV").run()
    app.text_input(key="csv_code").set_value(_CSV_SYMBOL)
    header = "ts_code,trade_date,open,high,low,close,volume_shares,amount_cny\n"
    rows = []
    for index in range(_CSV_COUNT):
        day = _FIRST + timedelta(days=index)
        price = 10 + index % 3
        rows.append(f"{_CSV_SYMBOL},{day},{price},{price + 1},{price - 1},{price},500,5000")
    app.file_uploader[0].set_value(
        ("synthetic.csv", (header + "\n".join(rows)).encode(), "text/csv")
    )
    next(button for button in app.button if button.label == "导入并筛选").click().run()
    assert not app.exception and not app.error


def _assert_history_charts(app: AppTest, cutoff: date) -> None:
    assert {"K 线与指标", "策略回测"} <= {tab.label for tab in app.tabs}
    assert not app.exception and not app.error
    traces = [
        trace for chart in app.get("plotly_chart") for trace in json.loads(chart.proto.spec)["data"]
    ]
    for series in (
        next(trace for trace in traces if trace["type"] == "candlestick"),
        next(trace for trace in traces if trace.get("name") == "买入持有"),
    ):
        assert series["x"][-1] == cutoff.isoformat()


def test_csv_save_requires_consent_and_repeated_save_is_idempotent(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    store = _offline_store(tmp_path, monkeypatch)
    app = AppTest.from_file(str(_APP), default_timeout=30).run()
    assert not store.path.parent.exists()
    _watch(app, _POOL_SOURCE)
    assert any("本机股票池为空" in message.value for message in app.info)
    assert not store.path.parent.exists()

    _upload_complete_csv(app)
    assert app.button(key="csv_import_save").disabled
    assert not store.path.parent.exists()
    app.checkbox(key="csv_import_consent").check().run()
    assert not app.button(key="csv_import_save").disabled
    assert not store.path.parent.exists()
    app.button(key="csv_import_save").click().run()
    assert not app.exception and not app.error
    assert any(f"新增 {_CSV_COUNT} 条" in message.value for message in app.success)
    saved = store.summaries()
    assert [(row.symbol, row.count) for row in saved] == [(_CSV_SYMBOL, _CSV_COUNT)]

    app.button(key="csv_import_save").click().run()
    assert not app.exception and not app.error
    assert any("新增 0 条" in message.value for message in app.success)
    assert store.summaries() == saved


def test_manual_tushare_save_pool_sync_historical_charts_and_removal(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    store = _offline_store(tmp_path, monkeypatch)
    monkeypatch.setenv("TUSHARE_TOKEN", "synthetic-test-token")
    initial_end = date(2025, 1, 27)
    latest = initial_end
    calls: list[dict[str, str]] = []

    def response(body: bytes) -> bytes:
        request = json.loads(body)
        params = request["params"]
        calls.append(params)
        assert request["api_name"] == "daily"
        assert request["fields"] == "ts_code,trade_date,open,high,low,close,vol,amount"
        end = date.fromisoformat(params["end_date"])
        count = _CSV_COUNT if len(calls) == 1 else 1
        items = [
            [
                params["ts_code"],
                (end - timedelta(days=index)).strftime("%Y%m%d"),
                12,
                13,
                11,
                12,
                5,
                6,
            ]
            for index in range(count)
        ]
        return json.dumps(
            {"code": 0, "data": {"fields": request["fields"].split(","), "items": items}}
        ).encode()

    monkeypatch.setattr(tushare_daily, "_post", response)
    monkeypatch.setattr(tushare_daily, "latest_closed_date", lambda: latest)
    app = AppTest.from_file(str(_APP), default_timeout=30).run()
    assert next(button for button in app.button if button.label == "更新行情").disabled
    assert not calls and not store.path.parent.exists()
    app.checkbox(key="ts_enabled").check().run()
    assert not calls and not store.path.parent.exists()
    next(button for button in app.button if button.label == "更新行情").click().run()
    assert not app.exception and not app.error
    assert len(calls) == 1 and calls[0]["ts_code"] == _TS_SYMBOL
    assert not store.path.parent.exists()
    assert app.button(key="tushare_daily_save").disabled
    app.checkbox(key="tushare_daily_consent").check().run()
    assert not store.path.parent.exists()
    app.button(key="tushare_daily_save").click().run()
    assert [(row.symbol, row.count) for row in store.summaries()] == [(_TS_SYMBOL, _CSV_COUNT)]
    assert len(calls) == 1

    _upload_complete_csv(app)
    app.checkbox(key="csv_import_consent").check().run()
    app.button(key="csv_import_save").click().run()
    _watch(app, _POOL_SOURCE)
    app.selectbox(key="pool_symbol").set_value(_TS_SYMBOL).run()
    _assert_history_charts(app, initial_end)
    historical_cutoff = initial_end - timedelta(days=3)
    app.date_input(key="personal_cutoff").set_value(historical_cutoff).run()
    _assert_history_charts(app, historical_cutoff)
    assert len(calls) == 1

    latest = date(2025, 1, 31)
    assert next(button for button in app.button if button.label == "同步所选股票").disabled
    app.multiselect(key="pool_sync_selection").set_value([_TS_SYMBOL])
    app.checkbox(key="pool_sync_consent").check().run()
    assert len(calls) == 1
    next(button for button in app.button if button.label == "同步所选股票").click().run()
    assert not app.exception and not app.error
    assert calls[1:] == [{"ts_code": _TS_SYMBOL, "start_date": "20250128", "end_date": "20250131"}]
    report = next(table.value for table in app.dataframe if "新增" in table.value.columns)
    assert report[["代码", "状态", "新增"]].values.tolist() == [[_TS_SYMBOL, "已同步", 1]]
    assert store.read(_TS_SYMBOL).rows[-1].trade_date == latest

    app.button(key="pool_remove").click().run()
    assert not app.exception and not app.error
    assert [row.symbol for row in store.summaries()] == [_CSV_SYMBOL]
    app.button(key="pool_clear").click().run()
    assert not app.exception and not app.error
    assert store.summaries() == ()
    assert any("本机股票池为空" in message.value for message in app.info)
    assert len(calls) == 2


def test_twenty_stock_universe_supports_historical_replay_without_local_storage(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    store = _offline_store(tmp_path, monkeypatch)
    app = AppTest.from_file(str(_APP), default_timeout=30).run()
    _watch(app, _SAMPLE_SOURCE)
    picker = app.selectbox(key="universe_code")
    assert len(picker.options) == 20 and len(set(picker.options)) == 20
    picker.select_index(3).run()
    benchmark = next(table.value for table in app.dataframe if "收盘点位" in table.value.columns)
    assert len(benchmark) == 200
    cutoff = date.fromisoformat(benchmark["日期"].iloc[25])
    app.date_input(key="universe_cutoff").set_value(cutoff).run()
    _assert_history_charts(app, cutoff)
    benchmark = next(table.value for table in app.dataframe if "收盘点位" in table.value.columns)
    assert benchmark["日期"].iloc[-1] == cutoff.isoformat()
    assert not store.path.parent.exists()
