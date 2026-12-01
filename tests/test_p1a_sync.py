"""Use synthetic HTTP responses and a temporary store through the incremental workflow."""

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from quantpilot.data.contracts import OHLCVBar, StockSymbol
from quantpilot.errors import DataValidationError
from quantpilot.screener import tushare_daily as api
from quantpilot.screener.personal_store import PersonalPoolStore
from quantpilot.screener.personal_sync import synchronize_pool
from quantpilot.screener.service import DailyHistory, ScreenDay


def _seed(store, symbol, day, factor=None):
    price = Decimal(10)
    bar = OHLCVBar(StockSymbol.parse(symbol), day, price, price, price, price, 100, price * 100)
    row = ScreenDay(day, price, bar.amount, bar, factor)
    store.append(DailyHistory(symbol, (row,)), "csv_import", datetime(2025, 1, 1, tzinfo=UTC))


def test_manual_increment_only_one_failed_stock_and_account_limit(monkeypatch, tmp_path):
    store = PersonalPoolStore(tmp_path / "personal" / "pool.sqlite3")
    codes = tuple(f"60000{i}.SH" for i in range(6))
    end = date(2024, 10, 18)  # Friday
    for i, code in enumerate(codes):
        _seed(
            store, code, end if i == 0 else end - timedelta(days=2), Decimal(1) if i == 1 else None
        )
    calls = []

    def reply(body):
        request = json.loads(body)
        p = request["params"]
        code = p["ts_code"]
        calls.append(code)
        assert (p["start_date"], p["end_date"]) == ("20241017", "20241018")
        if code == codes[3]:
            return b'{"code":0, "data":null}'
        if code == codes[4]:
            return json.dumps({"code": 401, "msg": "too many calls"}).encode()
        fields = request["fields"].split(",")
        return json.dumps(
            {
                "code": 0,
                "data": {"fields": fields, "items": [[code, "20241018", 11, 12, 10, 11, 10, 11]]},
            }
        ).encode()

    monkeypatch.setattr(api, "_post", reply)
    monkeypatch.setattr(api, "latest_closed_date", lambda: end + timedelta(days=2))
    monkeypatch.setenv("TUSHARE_TOKEN", "offline-fixture")
    with pytest.raises(DataValidationError, match="启用"):
        synchronize_pool(store, codes, enabled=False)
    for bad in ((), tuple(str(i) for i in range(31)), (codes[0], codes[0]), ("000001.SZ",)):
        with pytest.raises(DataValidationError):
            synchronize_pool(store, bad, enabled=True)
    assert not calls
    results = synchronize_pool(store, codes, enabled=True)
    assert [r.status for r in results] == ["已是最新", "已跳过", "已同步", "失败", "失败", "未请求"]
    assert results[2].added == 1 and calls == list(codes[2:5])
    assert [s.count for s in store.summaries()] == [1, 1, 2, 1, 1, 1]
    assert store.read(codes[2], end).rows[-1].bar.volume == 1000
    assert synchronize_pool(store, (codes[2],), enabled=True)[0].status == "已是最新"
    assert len(calls) == 3
