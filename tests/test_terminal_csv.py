"""Self-authored daily CSVs, independent window arithmetic and immutable session history."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, localcontext
from importlib.resources import files

import pytest

from quantpilot.errors import DataValidationError
from quantpilot.governance.temporal import AvailabilityBasis
from quantpilot.screener.service import ScreenStatus
from quantpilot.screener.terminal_csv import read_terminal_csv

_RECEIPT = datetime(2026, 5, 1, tzinfo=UTC)
_HEADER = "股票代码,日期,收盘价(元/股),成交额(元)"
_SAMPLE = files("quantpilot.ui").joinpath("601398-synthetic.csv").read_text(encoding="utf-8")


def test_sample_arithmetic_and_dated_replay() -> None:
    history = read_terminal_csv(_SAMPLE.encode(), "601398", _RECEIPT)
    cutoff = date(2026, 3, 27)
    assert history.synthetic_example and len(history.rows) == 20
    assert history.last_import.basis is AvailabilityBasis.IMPORT
    assert history.last_import.received_at == history.last_import.recorded_at == _RECEIPT
    assert history.last_import.economic_date is history.last_import.published_at is None
    before = history.screen(cutoff, Decimal(1000))
    day, count, decision = before
    assert (day, count) == (cutoff, 20)
    assert (decision.close, decision.sma20, decision.median_amount_cny) == (
        12,
        Decimal("10.1"),
        1000,
    )
    assert decision.status is ScreenStatus.SELECTED
    assert history.screen(cutoff, Decimal(1001))[2].reasons == ("median_amount_below_threshold",)
    assert history.screen(date(2026, 3, 26), Decimal(1000))[2].reasons == ("insufficient_history",)
    assert history.screen(date(2026, 3, 1), Decimal(0))[:2] == (None, 0)

    header = _SAMPLE.splitlines()[0]
    later = _RECEIPT + timedelta(days=1)
    new_row = "601398,2026-03-30,8,0,合成示例"
    for upload in (_SAMPLE.rstrip() + "\n" + new_row, header + "\n" + new_row):
        extended = history.append(read_terminal_csv(upload.encode(), "601398", later))
        assert extended.screen(cutoff, Decimal(1000)) == before
        assert extended.screen(date(2026, 3, 29), Decimal(1000)) == before
        assert (
            extended.screen(date(2026, 3, 30), Decimal(1000))[2].status is ScreenStatus.NOT_SELECTED
        )
        assert extended.append(history) is extended
    for conflict in (new_row.replace("03-30", "03-27"), new_row.replace("03-30", "03-22")):
        with pytest.raises(DataValidationError, match="回补"):
            history.append(read_terminal_csv((header + "\n" + conflict).encode(), "601398", later))
    assert history.screen(cutoff, Decimal(1000)) == before


def test_bare_headers_gbk_leading_zeros_exact_conversion_and_order() -> None:
    data = (
        "证券代码,交易日期,收盘,成交金额,成交量(手)\n"
        "000001.SZ,20260303,1.1,0,99\n000001.SZ,2026/03/02,1.0,12.34567,123"
    )
    with localcontext() as context:
        context.prec = 2
        history = read_terminal_csv(data.encode("gbk"), "000001", _RECEIPT, amount_unit="万元")
    assert history.code == "000001.SZ" and not history.synthetic_example
    assert [r.amount for r in history.rows] == [Decimal("123456.7"), Decimal(0)]
    assert history.rows[0].trade_date == date(2026, 3, 2)


def test_missing_amount_never_borrows_an_older_observation() -> None:
    data = _SAMPLE.replace("1950,合成示例", ",合成示例")
    history = read_terminal_csv(data.encode("utf-8-sig"), "601398", _RECEIPT)
    _, _, row = history.screen(history.rows[-1].trade_date, Decimal(0))
    assert (row.status, row.reasons) == (ScreenStatus.INDETERMINATE, ("missing_amount",))
    assert (row.close, row.sma20, row.median_amount_cny) == (12, Decimal("10.1"), None)


def test_upload_size_and_explicit_units() -> None:
    with pytest.raises(DataValidationError, match="超过 1 MB"):
        read_terminal_csv(b"x" * (1024 * 1024 + 1), "601398", _RECEIPT)
    text = "stock_code,date,close,amount,amount_unit,currency\n000001.SZ,20260303,2,1,CNY,RMB"
    result = read_terminal_csv(text.encode(), "000001.SZ", _RECEIPT)
    assert result.rows[0].amount == Decimal(1)
    with pytest.raises(DataValidationError, match="币种"):
        read_terminal_csv(text.replace("RMB", "USD").encode(), "000001.SZ", _RECEIPT)
    with pytest.raises(DataValidationError, match="单位缺失、冲突"):
        read_terminal_csv(text.encode(), "000001.SZ", _RECEIPT, amount_unit="万元")
    with pytest.raises(DataValidationError, match="不一致"):
        read_terminal_csv(text.encode(), "000001.SH", _RECEIPT)


@pytest.mark.parametrize(
    ("header", "rows", "message"),
    [
        (_HEADER, "123,2026-03-02,10,99", "六位"),
        (_HEADER, "601398,2026-03-02,10,99\n600000,2026-03-03,10,99", "不一致"),
        (_HEADER, "601398.SH,2026-03-02,10,99\n601398.SZ,2026-03-03,10,99", "不同证券"),
        (_HEADER.replace("股票代码,", ""), "2026-03-02,10,99", "股票代码"),
        (_HEADER.replace("收盘价(元/股)", "开盘价"), "601398,2026-03-02,10,99", "收盘价"),
        (_HEADER.replace("成交额(元)", "成交量(手)"), "601398,2026-03-02,10,99", "请勿使用成交量"),
        (_HEADER.replace("成交额(元)", "成交额"), "601398,2026-03-02,10,99", "单位缺失"),
        (_HEADER.replace("成交额(元)", "成交额(美元)"), "601398,2026-03-02,10,99", "单位不受支持"),
        (_HEADER + ",amount_cny", "601398,2026-03-02,10,99,12", "多列"),
        (_HEADER + ",成交额单位", "601398,2026-03-02,10,99,手", "单位缺失、冲突"),
        (_HEADER + ",价格单位", "601398,2026-03-02,10,99,港元", "人民币元/股"),
        (_HEADER + ",复权方式", "601398,2026-03-02,10,99,前复权", "不复权"),
        (_HEADER, "601398,2026-02-30,10,99", "日期无效"),
        (_HEADER, "601398,03/02/26,10,99", "日期格式"),
        (_HEADER, "601398,2026-05-01,10,99", "尚未收盘"),
        (_HEADER, "601398,2026-03-02,10,99\n601398,2026-03-02,10,99", "日期.*重复"),
        (_HEADER, "601398,2026-03-02,0,99", "大于零"),
        (_HEADER, "601398,2026-03-02,,99", "收盘价"),
        (_HEADER, "601398,2026-03-02,10,NaN", "成交额"),
        (_HEADER, "601398,2026-03-02,10,-1", "成交额"),
        (_HEADER, "601398,2026-03-02,10", "列数"),
        (_HEADER, "", "没有日线"),
    ],
)
def test_rejects_bad_input(header: str, rows: str, message: str) -> None:
    with pytest.raises(DataValidationError, match=message):
        read_terminal_csv((header + "\n" + rows).encode(), "601398", _RECEIPT)
