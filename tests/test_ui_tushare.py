"""Real Streamlit widgets against self-authored responses; no network transport."""

import json
from datetime import date, timedelta
from pathlib import Path

from streamlit.testing.v1 import AppTest
from test_tushare_daily import sample

from quantpilot.screener import tushare_daily
from quantpilot.ui import app as ui_app


def test_manual_update_is_opt_in_and_errors_do_not_masquerade_as_fresh(monkeypatch):
    calls = []

    def post(body):
        args = json.loads(body)
        calls.append(args["params"]["ts_code"])
        last = date.fromisoformat(args["params"]["end_date"]) - timedelta(days=1)
        return (
            sample(last) if len(calls) == 1 else b'{"code":2002,"msg":"invalid token TESTSECRET"}'
        )

    monkeypatch.setattr(tushare_daily, "_post", post)
    monkeypatch.setenv("TUSHARE_TOKEN", "TESTSECRET")
    at = AppTest.from_file(str(Path(ui_app.__file__)), default_timeout=30).run()
    assert at.button[0].disabled and not calls
    at.checkbox(key="ts_enabled").check().run()
    assert not calls
    at.button[0].click().run()
    assert not at.exception and not at.error
    assert [m.value for m in at.metric] == ["12", "10.1", "1000", "1000"]
    assert any(i.value == "601398.SH · 入选" for i in at.subheader)
    assert any("今天尚无" in i.value for i in at.warning)
    original_chart = json.loads(at.get("plotly_chart")[0].proto.spec)["data"]
    assert [trace["name"] for trace in original_chart] == ["收盘价", "MA20", "成交额"]
    assert [trace["y"][-1] for trace in original_chart] == [12, 10.1, 1950]
    history = at.session_state["_ts_history"]
    at.date_input(key="ts_cutoff").set_value(history.rows[-2].trade_date).run()
    historical_chart = json.loads(at.get("plotly_chart")[0].proto.spec)["data"]
    assert historical_chart[1]["y"] == [None] * 19
    assert historical_chart[0]["x"][-1] == history.rows[-2].trade_date.isoformat()
    at.date_input(key="ts_cutoff").set_value(history.rows[-1].trade_date).run()
    at.radio(key="ts_trend_count").set_value(20).run()
    at.text_input(key="ts_min_amount").set_value("1001").run()
    assert any(i.value == "601398.SH · 未入选" for i in at.subheader)
    assert json.loads(at.get("plotly_chart")[0].proto.spec)["data"] == original_chart
    at.text_input(key="ts_code").set_value("000001").run()
    assert not at.metric and calls == ["601398.SH"]
    at.text_input(key="ts_code").set_value("601398.SH").run()
    at.button[0].click().run()
    assert calls == ["601398.SH", "601398.SH"] and not at.metric and not at.get("plotly_chart")
    assert "Token 无效" in at.error[0].value and "TESTSECRET" not in repr(at.error[0].value)
    assert at.session_state["_ts_history"].code == "601398.SH"
