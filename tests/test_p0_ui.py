"""Drive P0 controls through the actual offline single-stock workbench."""

import json
from pathlib import Path

from streamlit.testing.v1 import AppTest

from quantpilot.ui import app as ui_app

APP = str(Path(ui_app.__file__).resolve())


def _table(app: AppTest, column: str):
    return next(item.value for item in app.dataframe if column in item.value.columns)


def _monthly_values(app: AppTest):
    assert not app.error and not app.exception
    figures = [json.loads(item.proto.spec) for item in app.get("plotly_chart")]
    return next(t["customdata"] for f in figures for t in f["data"] if t["type"] == "heatmap")


def test_wave_defaults_standard_fees_book_switch_and_undefined_ratios(monkeypatch):
    monkeypatch.delenv("TUSHARE_TOKEN", raising=False)
    app = AppTest.from_file(APP, default_timeout=30).run()
    fills = _table(app, "成交价")
    assert len(fills) == 6
    assert fills.iloc[0][["信号日（收盘）", "成交日（开盘）", "股数", "手续费（元）"]].tolist() == [
        "2024-02-08",
        "2024-02-10",
        4100,
        "99.69",
    ]
    app.radio(key="bt_strategy").set_value("双均线金叉死叉").run()
    assert len(_table(app, "成交价")) == 4
    app.radio(key="bt_cost_mode").set_value("A 股标准").run()
    app.checkbox(key="bt_performance").check().run()
    fills = _table(app, "印花税（元）")
    assert fills.iloc[0]["印花税（元）"] == "0.00" and fills.iloc[1]["印花税（元）"] != "0.00"
    strategy = _monthly_values(app)
    app.radio(key="bt_book").set_value("买入持有").run()
    assert strategy != _monthly_values(app)
    assert next(m.value for m in app.metric if m.label == "卖出结算胜率") == "—"
    app.text_input(key="bt_rf").set_value("0.02").run()
    app.text_input(key="bt_minimum").set_value("0").run()
    app.text_input(key="bt_cash").set_value("1.00").run()
    assert not app.error and not app.exception
    values = {m.label: m.value for m in app.metric}
    assert values["Sharpe Ratio"] == values["Calmar Ratio"] == "—"
    assert values["年化波动率"] == "0.00%"


def test_one_click_split_example_compares_false_exit_and_real_entitlements(monkeypatch):
    monkeypatch.delenv("TUSHARE_TOKEN", raising=False)
    app = AppTest.from_file(APP, default_timeout=30).run()
    app.radio(key="demo_case").set_value("除权送转对比").run()
    app.radio(key="bt_strategy").set_value("双均线金叉死叉").run()
    comparison = _table(app, "除权日净资产（元）")
    assert comparison["收盘委托"].tolist() == ["卖出", "卖出", "—"]
    assert comparison["该委托成交日"].tolist() == ["2024-05-24", "2024-05-24", "—"]
    assert comparison.iloc[1]["除权日持股"] == comparison.iloc[0]["除权日持股"] * 2
    app.radio(key="bt_signal_mode").set_value("时点动态前复权").run()
    assert _table(app, "成交价")["方向"].tolist() == ["买入"]
    assert _table(app, "入账现金（元）").iloc[0]["隔夜股数"] > 0
    assert not app.error and not app.exception


def test_csv_open_limit_switch_shows_both_block_reasons():
    app = AppTest.from_file(APP, default_timeout=30).run()
    app.radio(key="daily_source").set_value("日线 CSV").run()
    csv = "ts_code,trade_date,open,high,low,close,volume_shares,adj_factor\n" + "".join(
        f"600000.SH,2024-03-0{i},{op},{max(op, cl)},{min(op, cl)},{cl},500,1\n"
        for i, (op, cl) in enumerate([(9, 9), (9, 10), (11, 11), (11, 10), (9, 9), (9, 9)], start=1)
    )
    app.text_input(key="csv_code").set_value("600000.SH")
    app.file_uploader[0].set_value(("synthetic.csv", csv.encode(), "text/csv"))
    app.button[0].click().run()
    app.number_input(key="bt_window").set_value(2)
    app.checkbox(key="bt_limits").check().run()
    app.radio(key="bt_signal_mode").set_value("时点动态前复权").run()
    assert not app.exception and not app.error
    assert _table(app, "状态")["状态"].tolist() == [
        "开盘触及涨停，买单未成交",
        "已成交",
        "开盘触及跌停，卖单未成交",
        "已成交",
    ]
