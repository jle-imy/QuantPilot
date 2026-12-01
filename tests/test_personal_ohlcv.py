"""Self-authored wire and file fixtures for personal OHLCV inputs."""

import json
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, localcontext
from unittest.mock import Mock

import pytest

from quantpilot.data.contracts import OHLCVBar, StockSymbol
from quantpilot.errors import DataValidationError
from quantpilot.screener import tushare_daily
from quantpilot.screener.service import DailyHistory
from quantpilot.screener.terminal_csv import read_terminal_csv

_SYMBOL = "601398.SH"
_DAY = date(2026, 3, 2)
_RECEIPT = datetime(2026, 5, 1, tzinfo=UTC)
_FIELDS = "ts_code,trade_date,open,high,low,close,vol,amount"
_PRICE_COLUMNS = "代码,日期,开盘（元/股）,最高价,最低价(元),收盘"
_PRICE_VALUES = "601398,2026-03-02,10.20,10.7,9.8,10.1"


def test_manual_refresh_requests_eight_fields_once_and_decodes_reordered_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def reply(body: bytes) -> bytes:
        call = json.loads(body)
        end = date.fromisoformat(call["params"]["end_date"])
        return (
            '{"code":0,"data":{"fields":["close","trade_date","amount","vol",'
            '"ts_code","low","open","high"],"items":['
            f'[10.10,"{end:%Y%m%d}",3.01234567,123456.78,"601398.SH",9.8,10.20,10.7]]'
            "}}"
        ).encode()

    post = Mock(side_effect=reply)
    monkeypatch.setenv("TUSHARE_TOKEN", "offline-fixture")
    monkeypatch.setattr(tushare_daily, "_post", post)
    with localcontext() as context:
        context.prec = 2
        history = tushare_daily.refresh_daily(_SYMBOL, enabled=True, include_ohlcv=True)
    post.assert_called_once()
    call = json.loads(post.call_args.args[0])
    assert call["api_name"] == "daily"
    assert call["fields"] == _FIELDS
    assert call["params"]["ts_code"] == _SYMBOL
    (row,) = history.rows
    assert row.bar == OHLCVBar(
        StockSymbol.parse(_SYMBOL),
        date.fromisoformat(call["params"]["end_date"]),
        Decimal("10.20"),
        Decimal("10.7"),
        Decimal("9.8"),
        Decimal("10.10"),
        12345678,
        Decimal("3012.34567"),
    )
    assert row.amount == Decimal("3012.34567")


def test_extended_request_reuses_legacy_reply_without_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def reply(body: bytes) -> bytes:
        args = json.loads(body)
        row = [_SYMBOL, args["params"]["end_date"], 10, 0]
        return json.dumps(
            {
                "code": 0,
                "data": {"fields": ["ts_code", "trade_date", "close", "amount"], "items": [row]},
            }
        ).encode()

    post = Mock(side_effect=reply)
    monkeypatch.setenv("TUSHARE_TOKEN", "offline-fixture")
    monkeypatch.setattr(tushare_daily, "_post", post)
    history = tushare_daily.refresh_daily(_SYMBOL, enabled=True, include_ohlcv=True)
    post.assert_called_once()
    (row,) = history.rows
    assert row.bar is None
    assert row.amount == Decimal(0)


@pytest.mark.parametrize(
    ("changed_field", "value", "message"),
    [
        ("fields", "missing", "字段不完整"),
        ("fields", "duplicate", "字段不完整"),
        ("row", "missing", "列数"),
        ("ts_code", "601398.SZ", "证券"),
        ("open", None, "开盘价"),
        ("high", 9, "low and high"),
        ("low", 0, "positive Decimal"),
        ("vol", None, "成交量"),
        ("vol", 0.001, "整数股"),
        ("vol", True, "成交量"),
    ],
)
def test_extended_reply_rejects_bad_fields_and_values(
    changed_field: str, value: object, message: str
) -> None:
    names = _FIELDS.split(",")
    row: list[object] = [_SYMBOL, "20260302", 10.2, 10.7, 9.8, 10.1, 0, None]
    if changed_field == "fields":
        if value == "missing":
            names.remove("vol")
        else:
            names[6] = "close"
    elif changed_field == "row":
        row.pop()
    else:
        row[names.index(changed_field)] = value
    body = json.dumps({"code": 0, "data": {"fields": names, "items": [row]}}).encode()
    with pytest.raises(DataValidationError, match=message):
        tushare_daily._decode(body, _SYMBOL, _DAY, _DAY, include_ohlcv=True)


def test_csv_chinese_and_english_headers_preserve_optional_turnover_and_volume() -> None:
    text = (
        _PRICE_COLUMNS
        + ",成交量（手）,成交额(万元),数据性质\n"
        + _PRICE_VALUES
        + ",123456.78,12.345678,合成示例"
    )
    with localcontext() as context:
        context.prec = 2
        history = read_terminal_csv(text.encode("gb18030"), "601398", _RECEIPT)
    (row,) = history.rows
    assert history.synthetic_example and history.code == "601398"
    assert row.bar == OHLCVBar(
        StockSymbol.parse(_SYMBOL),
        _DAY,
        Decimal("10.20"),
        Decimal("10.7"),
        Decimal("9.8"),
        Decimal("10.1"),
        12345678,
        Decimal("123456.78"),
    )
    text = (
        "ts_code,trade_date,open,high,low,close,volume,volume_unit\n"
        "601398.SH,2026-03-02,10.2,10.7,9.8,10.1,0.00,shares"
    )
    (row,) = read_terminal_csv(text.encode(), _SYMBOL, _RECEIPT).rows
    assert row.bar is not None and row.bar.volume == 0 and row.amount is row.bar.amount is None


@pytest.mark.parametrize(
    ("tail_header", "tail_row", "message"),
    [
        (",成交额(元)", ",10", "成交量"),
        (",成交量", ",5", "成交量单位缺失"),
        (",成交量(手),成交量单位", ",5,股", "成交量单位缺失、冲突"),
        (",volume_shares", ",1.1", "整数股"),
        (",volume_lots", ",2.001", "整数股"),
        (",volume_lots", ",--", "成交量"),
        (",volume_shares,成交额(美元)", ",1,9", "单位不受支持"),
    ],
)
def test_csv_quote_errors_preserve_file_line(tail_header: str, tail_row: str, message: str) -> None:
    data = f"{_PRICE_COLUMNS}{tail_header}\n{_PRICE_VALUES}{tail_row}".encode()
    with pytest.raises(DataValidationError, match=f"CSV 第 [12] 行：.*{message}"):
        read_terminal_csv(data, "601398", _RECEIPT)


def test_csv_base_and_bar_fields_never_substitute_for_each_other() -> None:
    data = f"{_PRICE_COLUMNS},volume_shares\n{_PRICE_VALUES},1".encode()
    with pytest.raises(DataValidationError, match="须同时提供"):
        read_terminal_csv(data.replace("最低价(元)".encode(), b"broken"), "601398", _RECEIPT)
    with pytest.raises(DataValidationError, match="low and high"):
        read_terminal_csv(data.replace(b",9.8,", b",12,"), "601398", _RECEIPT)
    with pytest.raises(DataValidationError, match="交易所"):
        read_terminal_csv(data.replace(b"601398", b"777777"), "777777", _RECEIPT)
    with pytest.raises(DataValidationError, match="市场后缀不一致"):
        read_terminal_csv(data, "601398.SZ", _RECEIPT)
    history = read_terminal_csv(data, _SYMBOL, _RECEIPT)
    assert history.code == _SYMBOL
    (row,) = history.rows
    for changed in (
        {"trade_date": _DAY + timedelta(days=1)},
        {"amount": Decimal(0)},
        {"close": Decimal(2)},
    ):
        with pytest.raises(DataValidationError, match="不一致"):
            replace(row, **changed)
    with pytest.raises(DataValidationError, match="证券标识"):
        DailyHistory("000001.SZ", history.rows)


def test_ohlcv_append_rejects_conflicting_prices_even_when_screening_fields_match() -> None:
    data = f"{_PRICE_COLUMNS},volume_shares\n{_PRICE_VALUES},1".encode()
    history = read_terminal_csv(data, "601398", _RECEIPT)
    later = _RECEIPT + timedelta(minutes=1)
    assert history.append(read_terminal_csv(data, "601398", later)) is history
    conflicting = read_terminal_csv(data.replace(b",10.20,", b",10.21,"), "601398", later)
    with pytest.raises(DataValidationError, match="冲突"):
        history.append(conflicting)
    newer = read_terminal_csv(data.replace(b"2026-03-02", b"2026-03-03"), "601398", later)
    assert history.append(newer).rows == history.rows + newer.rows


def test_csv_volume_unit_choice_supports_generic_headers_and_rejects_contradiction() -> None:
    data = f"{_PRICE_COLUMNS},volume\n{_PRICE_VALUES},1.23".encode()
    history = read_terminal_csv(data, _SYMBOL, _RECEIPT, volume_unit="手")
    assert history.rows[0].bar is not None and history.rows[0].bar.volume == 123
    with pytest.raises(DataValidationError, match="冲突"):
        read_terminal_csv(
            data.replace(b"volume", b"volume_shares"), _SYMBOL, _RECEIPT, volume_unit="手"
        )
