"""Cover the offline corporate-action example and imported daily factor alignment."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from streamlit.testing.v1 import AppTest

from quantpilot.errors import DataValidationError
from quantpilot.screener.single_stock_demo import corporate_action_demo
from quantpilot.screener.terminal_csv import read_terminal_csv
from quantpilot.ui import terminal_csv as ui_csv

_RECEIPT = datetime(2026, 3, 5, tzinfo=UTC)
_HEADER = "ts_code,trade_date,open,high,low,close,volume_shares"
_FACTORS_CSV = (
    f"{_HEADER},adj_factor\n"
    "601398.SH,2026-03-03,10,12,9,10,500,2.040\n"
    "601398.SH,2026-03-02,10,12,9,10,500,1.000\n"
)


def test_old_csv_and_factor_sorting_and_append():
    old = read_terminal_csv(
        b"ts_code,trade_date,close,amount_cny\n601398.SH,2026-03-01,10,5000\n",
        "601398.SH",
        _RECEIPT,
    )
    assert old.rows[0].bar is None
    assert old.rows[0].adj_factor is None

    original = read_terminal_csv(_FACTORS_CSV.encode(), "601398.SH", _RECEIPT)
    assert [row.trade_date for row in original.rows] == [date(2026, 3, 2), date(2026, 3, 3)]
    assert [str(row.adj_factor) for row in original.rows] == ["1.000", "2.040"]
    assert original.append(original) is original

    later = f"{_HEADER},adj_factor\n601398.SH,2026-03-04,10,12,9,10,500,+2.04e0\n"
    appended = original.append(read_terminal_csv(later.encode(), "601398.SH", _RECEIPT))
    assert appended.rows[:2] == original.rows
    assert appended.rows[-1].adj_factor == Decimal("2.04")

    changed = read_terminal_csv(_FACTORS_CSV.replace("2.040", "2.05").encode(), "601398", _RECEIPT)
    with pytest.raises(DataValidationError, match="与已导入历史冲突"):
        original.append(changed)

    missing = f"{_HEADER}\n601398.SH,2026-03-04,10,12,9,10,500\n"
    with pytest.raises(DataValidationError, match="全部提供或全部省略"):
        original.append(read_terminal_csv(missing.encode(), "601398.SH", _RECEIPT))


@pytest.mark.parametrize("factor", ["0", "-1", "NaN", "sNaN", "Infinity", "", "--"])
def test_invalid_factors_report_the_csv_line(factor):
    data = _FACTORS_CSV.replace("1.000", factor).encode()
    with pytest.raises(DataValidationError, match="CSV 第 3 行.*adj_factor"):
        read_terminal_csv(data, "601398.SH", _RECEIPT)


def test_duplicate_factor_columns_are_rejected():
    with pytest.raises(DataValidationError, match="CSV 第 1 行.*多列.*复权因子"):
        read_terminal_csv(f"{_HEADER},adj_factor,复权因子\n".encode(), "601398.SH", _RECEIPT)


def test_demo_split_conserves_open_wealth_and_only_raw_signals_cross_down():
    history, (action,) = corporate_action_demo()
    assert len(history.rows) == 120
    j = next(i for i, row in enumerate(history.rows) if row.trade_date == action.ex_date)
    before, after = history.rows[j - 1 : j + 1]
    assert before.close == Decimal("10.20")
    assert after.bar is not None
    assert after.bar.open == Decimal("5.00")
    assert after.close == Decimal("5.01")
    assert 100 * before.close == (
        100 * action.split_ratio * after.bar.open + 100 * action.cash_dividend_per_share
    )
    assert after.adj_factor == Decimal("2.04")
    assert before.close / after.adj_factor == after.bar.open

    adjusted = []
    for row in history.rows:
        assert row.adj_factor is not None
        adjusted.append(row.close * row.adj_factor / after.adj_factor)
    raw = [row.close for row in history.rows]

    def gap(series: list[Decimal], i: int, short: int) -> Decimal:
        return sum(series[i - short + 1 : i + 1]) / short - sum(series[i - 19 : i + 1]) / 20

    for short in (1, 5):
        assert any(gap(raw, i - 1, short) <= 0 < gap(raw, i, short) for i in range(20, j))
        assert gap(raw, j - 1, short) > 0 > gap(raw, j, short)
        assert all(gap(adjusted, i, short) > 0 for i in range(j - 1, len(adjusted)))


def test_demo_and_csv_pass_only_factors_and_actions_through_cutoff(monkeypatch):
    displayed = []

    def capture(source, display_count, *, adj_factors=None, corporate_actions=()):
        displayed.append((source.data.bars, adj_factors, corporate_actions))

    monkeypatch.setattr(ui_csv, "show_single_stock", capture)
    demo = AppTest.from_string(
        "from quantpilot.ui.terminal_csv import render_demo\nrender_demo()"
    ).run()
    assert not demo.exception
    assert len(displayed[-1][0]) == 120 and displayed[-1][1:] == (None, ())
    demo.radio(key="demo_case").set_value("除权送转对比").run()
    bars, factors, (event,) = displayed[-1]
    assert len(bars) == len(factors) == 120
    demo.date_input(key="demo_cutoff").set_value(event.ex_date - timedelta(days=1)).run()
    assert not demo.exception
    bars, factors, events = displayed[-1]
    assert bars[-1].trade_date == event.ex_date - timedelta(days=2)
    assert factors == (Decimal(1),) * len(bars) and events == ()
    assert all("派发现金" not in c.value for c in demo.caption)

    csv = AppTest.from_string(
        "from quantpilot.ui.terminal_csv import render_terminal_csv\nrender_terminal_csv()"
    ).run()
    csv.text_input(key="csv_code").set_value("601398.SH")
    csv.file_uploader[0].set_value(("synthetic.csv", _FACTORS_CSV.encode(), "text/csv"))
    csv.button[0].click().run()
    assert not csv.exception and not csv.error
    bars, factors, events = displayed[-1]
    assert [bar.trade_date for bar in bars] == [date(2026, 3, 2), date(2026, 3, 3)]
    assert factors == (Decimal(1), Decimal("2.04")) and events == ()
    csv.date_input(key="csv_cutoff").set_value(date(2026, 3, 2)).run()
    assert not csv.exception and not csv.error
    bars, factors, events = displayed[-1]
    assert len(bars) == 1 and factors == (Decimal(1),) and events == ()
