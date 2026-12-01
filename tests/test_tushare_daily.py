"""Offline contract tests for the official daily wire format and the existing screen."""

import json
from datetime import date, timedelta
from decimal import Decimal, localcontext
from unittest.mock import Mock

import pytest

from quantpilot.errors import DataFetchError, DataValidationError
from quantpilot.governance.temporal import AvailabilityBasis
from quantpilot.screener import tushare_daily as api
from quantpilot.screener.service import ScreenStatus


def sample(last: date = date(2026, 3, 20)) -> bytes:
    # Self-authored rows only. Reverse chronology, reordered fields and exact thousand-CNY units.
    items = [
        [
            (last - timedelta(days=20 - i)).strftime("%Y%m%d"),
            12 if i == 20 else 10,
            "601398.SH",
            (2 * i - 1) / 20,
        ]
        for i in range(1, 21)
    ]
    return json.dumps(
        {
            "code": 0,
            "data": {
                "fields": ["trade_date", "close", "ts_code", "amount"],
                "items": list(reversed(items)),
            },
        }
    ).encode()


def test_refresh_only_after_opt_in_and_token(monkeypatch):
    monkeypatch.setattr(api, "_post", lambda body: pytest.fail("unexpected request"))
    monkeypatch.delenv("TUSHARE_TOKEN", raising=False)
    with pytest.raises(DataFetchError, match="启用"):
        api.refresh_daily("601398", enabled=False)
    with pytest.raises(DataFetchError, match="配置"):
        api.refresh_daily("601398", enabled=True)
    monkeypatch.setenv("TUSHARE_TOKEN", "offline-secret")
    with pytest.raises(DataValidationError, match="市场"):
        api.refresh_daily("601398.SZ", enabled=True)


def test_one_bounded_request_normalizes_and_screens(monkeypatch):
    calls = []

    def post(body):
        calls.append(json.loads(body))
        return sample(date.fromisoformat(calls[-1]["params"]["end_date"]))

    monkeypatch.setenv("TUSHARE_TOKEN", "offline-secret")
    monkeypatch.setattr(api, "_post", post)
    with localcontext() as ctx:
        ctx.prec = 2
        history = api.refresh_daily("601398", enabled=True)
    assert len(calls) == 1
    body = calls[0]
    assert body["api_name"] == "daily" and body["token"] == "offline-secret"
    assert body["fields"] == "ts_code,trade_date,close,amount"
    params = body["params"]
    assert params["ts_code"] == "601398.SH"
    assert date.fromisoformat(params["end_date"]) - date.fromisoformat(
        params["start_date"]
    ) == timedelta(days=730)
    assert history.receipt.basis is AvailabilityBasis.RECEIPT
    assert history.receipt.received_at == history.receipt.recorded_at
    assert history.receipt.economic_date is None
    assert history.rows[0].amount == 50
    day, count, row = history.screen(history.rows[-1].trade_date, Decimal(1000))
    assert count == 20 and day == date.fromisoformat(params["end_date"])
    assert (row.close, row.sma20, row.median_amount_cny) == (12, Decimal("10.1"), 1000)
    assert row.status is ScreenStatus.SELECTED
    assert "offline-secret" not in repr(history)


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("您的token无效 offline-secret", "Token 无效"),
        ("权限不足 offline-secret", "权限不足"),
        ("每分钟最多访问 offline-secret", "过于频繁"),
    ],
)
def test_provider_messages_never_reach_ui(message, expected):
    raw = json.dumps({"code": 2002, "msg": message}).encode()
    with pytest.raises(DataFetchError, match=expected) as caught:
        api._decode(raw, "601398.SH", date(2026, 1, 1), date(2026, 4, 1))
    assert "offline-secret" not in str(caught.value)


@pytest.mark.parametrize(
    ("mutation", "error"),
    [
        ("empty", "没有返回"),
        ("vol", "字段不完整"),
        ("wrong_stock", "证券"),
        ("duplicate", "日期重复"),
        ("outside", "区间"),
        ("nan", "数值"),
        ("bad_close", "收盘价"),
        ("bad_date", "日期"),
        ("bad_amount", "成交额"),
        ("malformed", "状态码"),
    ],
)
def test_rejects_unusable_responses(mutation, error):
    obj = json.loads(sample())
    data = obj["data"]
    row = data["items"][0]
    if mutation == "empty":
        data["items"] = []
    elif mutation == "vol":
        data["fields"][-1] = "vol"
    elif mutation == "wrong_stock":
        row[2] = "000001.SZ"
    elif mutation == "duplicate":
        data["items"].append(row)
    elif mutation == "outside":
        row[0] = "20260322"
    elif mutation == "nan":
        row[3] = float("nan")
    elif mutation == "bad_close":
        row[1] = 0
    elif mutation == "bad_amount":
        row[3] = -1
    elif mutation == "bad_date":
        row[0] = "20260230"
    else:
        obj.pop("code")
    with pytest.raises((DataValidationError, DataFetchError), match=error):
        api._decode(json.dumps(obj).encode(), "601398.SH", date(2026, 2, 1), date(2026, 3, 20))


def test_short_or_missing_amount_is_not_a_zero():
    obj = json.loads(sample())
    obj["data"]["items"][0][-1] = None
    start, end = date(2026, 3, 1), date(2026, 3, 20)
    rows = api._decode(json.dumps(obj).encode(), "601398.SH", start, end)
    assert rows[-1].amount is None
    history = api.DailyHistory("601398.SH", rows)
    assert history.screen(end, Decimal(0))[2].reasons == ("missing_amount",)
    assert history.screen(end - timedelta(days=1), Decimal(0))[2].reasons == (
        "insufficient_history",
    )


@pytest.mark.parametrize(
    ("status", "reason"),
    [
        (200, ""),
        (301, "暂时不可用"),
        (401, "Token 无效"),
        (403, "权限不足"),
        (429, "过于频繁"),
    ],
)
def test_transport_uses_only_official_tls_post_without_redirects(monkeypatch, status, reason):
    factory = Mock()
    monkeypatch.setattr(api, "HTTPSConnection", factory)
    conn = factory.return_value
    response = conn.getresponse.return_value
    response.status = status
    response.read.return_value = b"fixture"
    body = b'{"token":"OFFLINE"}'
    if reason:
        with pytest.raises(DataFetchError, match=reason):
            api._post(body)
        response.read.assert_not_called()
    else:
        assert api._post(body) == b"fixture"
    factory.assert_called_once_with("api.tushare.pro", timeout=12)
    conn.set_debuglevel.assert_called_once_with(0)
    conn.request.assert_called_once_with(
        "POST", "/", body, {"Content-Type": "application/json", "Accept": "application/json"}
    )
    conn.close.assert_called_once()
