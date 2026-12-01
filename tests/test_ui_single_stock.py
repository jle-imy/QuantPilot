"""Exercise the actual single-stock screens with synthetic inputs and offline transport."""

import json
from datetime import date, timedelta
from pathlib import Path

from streamlit.testing.v1 import AppTest

from quantpilot.screener import tushare_daily
from quantpilot.ui import app as ui_app

APP = str(Path(ui_app.__file__).resolve())


def _plots(app: AppTest) -> list[list[dict]]:
    assert not app.exception
    return [json.loads(plot.proto.spec)["data"] for plot in app.get("plotly_chart")]


def test_default_daily_source_follows_tushare_token_env(monkeypatch):
    monkeypatch.delenv("TUSHARE_TOKEN", raising=False)
    app = AppTest.from_file(APP, default_timeout=30).run()
    assert not app.exception and not app.error
    assert app.radio(key="daily_source").value == "离线演示（免 Token）"
    assert [t.label for t in app.tabs] == ["K 线与指标", "策略回测"]

    monkeypatch.setenv("TUSHARE_TOKEN", "   ")
    blank = AppTest.from_file(APP, default_timeout=30).run()
    assert blank.radio(key="daily_source").value == "离线演示（免 Token）"

    monkeypatch.setenv("TUSHARE_TOKEN", "offline-only")
    configured = AppTest.from_file(APP, default_timeout=30).run()
    assert configured.radio(key="daily_source").value == "Tushare Pro"
    assert any(item.value == "尚未获取行情" for item in configured.info)


def test_demo_has_two_strategies_dated_fills_and_independent_display_crop(monkeypatch):
    def unexpected_request(body):
        raise AssertionError("offline demo attempted transport")

    monkeypatch.setattr(tushare_daily, "_post", unexpected_request)
    monkeypatch.delenv("TUSHARE_TOKEN", raising=False)
    app = AppTest.from_file(APP, default_timeout=30).run()
    assert app.radio(key="daily_source").value == "离线演示（免 Token）"
    assert not app.error
    assert [t.label for t in app.tabs] == ["K 线与指标", "策略回测"]
    price, macd, rsi, equity = _plots(app)
    assert [t["type"] for t in price] == ["candlestick", "bar", "bar", "scatter", "scatter"]
    assert len(macd) == 3 and len(rsi) == 1
    assert [t["name"] for t in equity] == ["策略", "买入持有"]
    assert len(price[0]["x"]) == 60 and len(equity[0]["x"]) == 120
    app.radio(key="demo_trend_count").set_value(20).run()
    cropped = _plots(app)
    assert cropped[0][3]["y"] == price[3]["y"][-20:] and cropped[3] == equity
    for choice in ("收盘站上 MA", "双均线金叉死叉"):
        app.radio(key="bt_strategy").set_value(choice).run()
        assert not app.error and not app.exception
        fills = app.dataframe[1].value
        assert len(fills) >= 2 and set(fills["方向"]) == {"买入", "卖出"}
        days = equity[0]["x"]
        for signal, fill in zip(fills["信号日（收盘）"], fills["成交日（开盘）"], strict=True):
            assert days[days.index(signal) + 1] == fill
    assert _plots(app)[3][0]["y"] != equity[0]["y"]
    app.radio(key="bt_book").set_value("买入持有").run()
    assert app.dataframe[1].value["成交日（开盘）"].tolist() == [equity[0]["x"][1]]
    app.text_input(key="bt_cash").set_value("0.01").run()
    assert any("没有成交" in item.value for item in app.info)
    assert app.metric[-4].value == "0.00%"
    app.text_input(key="bt_fee").set_value("-1").run()
    assert app.error and len(_plots(app)) == 3


def test_complete_tushare_chart_reuses_one_response_for_parameters_cutoff_and_strategy(monkeypatch):
    calls = []

    def post(body):
        call = json.loads(body)
        calls.append(call)
        fields = call["fields"].split(",")
        end = date.fromisoformat(call["params"]["end_date"]) - timedelta(days=1)
        rows = [
            [
                "601398.SH",
                (end - timedelta(days=i)).strftime("%Y%m%d"),
                10,
                12,
                9,
                10 + i % 3,
                1.23,
                4.567,
            ]
            for i in range(31)
        ]
        return json.dumps({"code": 0, "data": {"fields": fields, "items": rows}}).encode()

    monkeypatch.setattr(tushare_daily, "_post", post)
    monkeypatch.setenv("TUSHARE_TOKEN", "offline-only")
    app = AppTest.from_file(APP, default_timeout=30).run()
    app.checkbox(key="ts_enabled").check().run()
    assert not calls
    app.button[0].click().run()
    price = _plots(app)[0]
    assert price[1]["y"] == [123] * 31 and price[2]["y"] == [4567] * 31
    app.number_input(key="ma_window").set_value(3)
    next(b for b in app.button if b.label == "应用计算参数").click().run()
    assert _plots(app)[0][3]["y"][:3] == [None, None, 11]
    day = date.fromisoformat(price[0]["x"][12])
    app.date_input(key="ts_cutoff").set_value(day).run()
    app.radio(key="bt_strategy").set_value("双均线金叉死叉").run()
    assert not app.error
    assert all(t["x"][-1] == day.isoformat() for figure in _plots(app) for t in figure)
    assert (
        len(calls) == 1
        and calls[0]["fields"] == "ts_code,trade_date,open,high,low,close,vol,amount"
    )


def test_csv_with_no_turnover_keeps_gaps_and_invalid_upload_clears_analysis():
    csv_data = (
        "ts_code,trade_date,open,high,low,close,volume,数据性质\n"
        "601398.SH,2026-03-02,10,10.25,9.77,10.10,500,合成示例\n"
        "601398.SH,2026-03-03,10.10,10.25,9.77,10.20,600,合成示例\n"
    ).encode()
    app = AppTest.from_file(APP, default_timeout=30).run()
    app.radio(key="daily_source").set_value("日线 CSV").run()
    app.text_input(key="csv_code").set_value("601398.SH").run()
    app.selectbox(key="csv_volume_unit").set_value("股")
    app.file_uploader[0].set_value(("synthetic.csv", csv_data, "text/csv"))
    app.button[0].click().run()
    assert not app.error
    price, _, _, equity = _plots(app)
    assert price[2]["y"] == [None, None]
    assert len(equity[1]["y"]) == 2
    app.radio(key="bt_book").set_value("买入持有").run()
    ledger = app.dataframe[1].value
    assert ledger["开盘价"].tolist() == ["10.10"]
    assert ledger["成交日（开盘）"].tolist() == ["2026-03-03"]
    app.file_uploader[0].set_value(("invalid.csv", csv_data.replace(b"9.77", b"20.0"), "text/csv"))
    app.button[0].click().run()
    assert app.error and not _plots(app) and not app.metric
