"""Browser-only entry point. Replace the transport for this entire disposable process."""

import json
from datetime import date, timedelta

import streamlit as st

from quantpilot.screener import tushare_daily
from quantpilot.ui.app import main


def fixture_post(body: bytes) -> bytes:
    payload = json.loads(body)
    assert payload["api_name"] == "daily" and payload["token"] == "offline-browser-fixture"
    params = payload["params"]
    if params["ts_code"] != "601398.SH":
        return b'{"code":2002,"msg":"invalid token offline-browser-fixture"}'
    end = date.fromisoformat(params["end_date"])
    items = [
        ["601398.SH", (end - timedelta(days=i)).strftime("%Y%m%d"), 12 if i == 0 else 10, 1]
        for i in range(20)
    ]
    return json.dumps(
        {
            "code": 0,
            "data": {"fields": ["ts_code", "trade_date", "close", "amount"], "items": items},
        }
    ).encode()


tushare_daily._post = fixture_post
main()
st.caption("浏览器离线验收 · 自编合成响应")
