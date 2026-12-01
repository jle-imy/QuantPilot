"""Exercise the offline watchlist through the real Streamlit widgets and CLI."""

import json
import subprocess
import sys
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from streamlit.testing.v1 import AppTest

from quantpilot.ui import app as ui_app

_APP = Path(ui_app.__file__).resolve()
_SCREEN_DATE = date(2026, 4, 30)
_EARLY = "2026-04-30T16:00:00+08:00"
_LATE = "2026-04-30T17:00:00+08:00"
_CN_STATUS = {
    "selected": "入选",
    "not_selected": "未入选",
    "indeterminate": "不可判断",
}


def _watchlist() -> AppTest:
    app = AppTest.from_file(str(_APP), default_timeout=30).run()
    assert not app.exception
    app.sidebar.radio(key="workspace_page").set_value("自选股筛选").run()
    assert not app.exception and not app.error
    return app


def _cli(cutoff: str, workdir: Path) -> dict[str, Any]:
    process = subprocess.run(
        [
            sys.executable,
            "-B",
            "-m",
            "quantpilot.screener.cli",
            "--date",
            _SCREEN_DATE.isoformat(),
            "--cutoff",
            cutoff,
            "--min-median-amount-cny",
            "1000",
        ],
        cwd=workdir,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )
    assert process.returncode == 0, process.stderr
    assert not process.stderr
    return json.loads(process.stdout)


def _main_text(app: AppTest) -> str:
    return "\n".join(
        str(element.value)
        for kind in ("markdown", "caption", "subheader", "info", "warning", "error")
        for element in app.main.get(kind)
    )


def _rendered_statuses(app: AppTest) -> list[str]:
    return [
        label
        for item in app.main.markdown
        for label in _CN_STATUS.values()
        if item.value.startswith(f"**{label}** · ")
    ]


def _summary(app: AppTest) -> dict[str, int]:
    counts = Counter(_rendered_statuses(app))
    return {label: counts[label] for label in _CN_STATUS.values()}


def _plot(app: AppTest) -> dict[str, Any]:
    charts = app.get("plotly_chart")
    assert len(charts) == 1
    return json.loads(charts[0].proto.spec)


def _trace(plot: dict[str, Any], kind: str) -> dict[str, Any]:
    (trace,) = [trace for trace in plot["data"] if trace["type"] == kind]
    return trace


def _details(app: AppTest) -> Any:
    (detail,) = app.dataframe
    assert detail.editing_mode == "read_only"
    return detail.value


def test_watchlist_cutoff_round_trip_matches_cli(tmp_path: Path) -> None:
    app = _watchlist()
    assert app.sidebar.date_input(key="watch_date").value == _SCREEN_DATE
    assert "合成" in _main_text(app)

    for cutoff, expected in ((_EARLY, (1, 2, 3)), (_LATE, (2, 2, 2)), (_EARLY, (1, 2, 3))):
        app.sidebar.text_input(key="watch_cutoff").set_value(cutoff).run()
        assert not app.exception and not app.error
        report = _cli(cutoff, tmp_path)
        assert report["is_synthetic"] is True and report["counts"]["total"] == 6
        assert tuple(report["counts"][code] for code in _CN_STATUS) == expected
        assert _summary(app) == {
            label: report["counts"][code] for code, label in _CN_STATUS.items()
        }
        assert [
            button.key for button in app.button if (button.key or "").startswith("watch_open_")
        ] == [f"watch_open_{row['symbol']}" for row in report["results"]]
        assert _rendered_statuses(app) == [_CN_STATUS[row["status"]] for row in report["results"]]
        assert "两者相等，差 0 元/股，未满足严格大于条件" in _main_text(app)
        assert not app.get("plotly_chart")


def test_drilldown_uses_visible_history_and_crops_only_the_display() -> None:
    app = _watchlist()
    app.button(key="watch_open_000005.SZ").click().run()
    assert not app.exception and not app.error

    early = _plot(app)
    price = _trace(early, "candlestick")
    assert len(price["x"]) == 20 and price["x"][-1] == "2026-04-28"
    assert price["close"][-1] == 10
    assert _trace(early, "bar")["x"] == price["x"]
    assert _trace(early, "scatter")["y"][-1] == 10
    early_rows = _details(app)
    assert len(early_rows) == 20 and early_rows.iloc[-1]["date"] == "2026-04-28"
    assert "最后可见日期" in _main_text(app) and "2026-04-28" in _main_text(app)
    assert _rendered_statuses(app) == ["不可判断"]

    app.sidebar.text_input(key="watch_cutoff").set_value(_LATE).run()
    assert not app.exception and not app.error
    late = _plot(app)
    price = _trace(late, "candlestick")
    assert len(price["x"]) == 21 and price["x"][-1] == "2026-04-30"
    assert price["close"][-1] == 12
    assert _trace(late, "bar")["y"][-1] == 100
    assert _trace(late, "scatter")["y"][-1] == 10.1
    late_rows = _details(app)
    assert len(late_rows) == 21
    assert late_rows.iloc[-1][["date", "close", "ma.ma", "volume", "amount"]].to_dict() == {
        "date": "2026-04-30",
        "close": "12",
        "ma.ma": "10.1",
        "volume": "100",
        "amount": "1950",
    }
    assert _rendered_statuses(app) == ["入选"]
    assert "高 1.9 元/股" in _main_text(app)
    assert "中位数 1000 元，门槛 1000 元，两者相等，差 0 元，恰好达标" in _main_text(app)

    app.sidebar.text_input(key="watch_cutoff").set_value(_EARLY).run()
    assert _rendered_statuses(app) == ["不可判断"]
    assert _plot(app) == early and _details(app).equals(early_rows)
    app.sidebar.text_input(key="watch_cutoff").set_value(_LATE).run()

    app.sidebar.text_input(key="watch_threshold").set_value("1001").run()
    assert not app.exception and not app.error
    assert _rendered_statuses(app) == ["未入选"]
    assert "中位数 1000 元，门槛 1001 元，中位数低 1 元" in _main_text(app)
    assert _plot(app) == late
    assert _details(app).equals(late_rows)

    app.date_input(key="watch_plot_range").set_value((date(2026, 4, 28), _SCREEN_DATE)).run()
    assert not app.exception and not app.error
    cropped = _plot(app)
    assert _trace(cropped, "candlestick")["x"] == ["2026-04-28", "2026-04-30"]
    assert _trace(cropped, "scatter")["y"] == [10, 10.1]
    assert _rendered_statuses(app) == ["未入选"]
    assert _details(app).equals(late_rows)
    assert "最后可见日期" in _main_text(app) and "2026-04-30" in _main_text(app)

    app.button(key="watch_back").click().run()
    assert not app.exception and not app.error
    assert _summary(app) == {"入选": 0, "未入选": 4, "不可判断": 2}
    assert not app.get("plotly_chart")

    app.sidebar.text_input(key="watch_threshold").set_value("1000")
    app.sidebar.text_input(key="watch_cutoff").set_value(_EARLY).run()
    app.button(key="watch_open_000005.SZ").click().run()
    app.date_input(key="watch_plot_range").set_value((date(2026, 3, 21), date(2026, 4, 28))).run()
    assert not app.exception and not app.error
    assert _rendered_statuses(app) == ["不可判断"]
    assert _plot(app) == early
    assert _details(app).equals(early_rows)


@pytest.mark.parametrize(
    ("symbol", "count", "status", "reason"),
    [
        ("000003.SZ", 21, "未入选", "成交额"),
        ("000004.SZ", 19, "不可判断", "不足"),
        ("000006.SZ", 21, "不可判断", "缺失"),
    ],
)
def test_direct_detail_preserves_zero_short_history_and_missing_amount(
    symbol: str, count: int, status: str, reason: str
) -> None:
    app = _watchlist()
    app.sidebar.text_area(key="watch_symbols").set_value(symbol).run()
    assert not app.exception and not app.error
    text = _main_text(app)
    assert symbol in text and reason in text
    assert _rendered_statuses(app) == [status]
    assert all(button.key != "watch_back" for button in app.button)
    rows = _details(app)
    assert len(rows) == count
    plot = _plot(app)
    assert len(_trace(plot, "candlestick")["x"]) == count
    if symbol == "000003.SZ":
        assert rows["amount"].tolist() == ["0"] * count
        assert _trace(plot, "bar")["y"] == [0] * count
        app.sidebar.text_input(key="watch_threshold").set_value("0").run()
        assert not app.exception and not app.error
        assert _rendered_statuses(app) == ["入选"]
        assert _plot(app) == plot
    elif symbol == "000004.SZ":
        assert rows["ma.ma"].isna().all()
        assert _trace(plot, "scatter")["y"] == [None] * count
    else:
        assert rows["amount"].isna().sum() == 1
        assert _trace(plot, "scatter")["y"][-1] == 10.1


def test_symbol_list_delimiters_and_unloaded_input_never_reuse_old_details() -> None:
    app = _watchlist()
    app.sidebar.text_area(key="watch_symbols").set_value("000001.SZ, 000005.SZ\n000006.SZ").run()
    assert not app.exception and not app.error
    assert {button.key for button in app.button} >= {
        "watch_open_000001.SZ",
        "watch_open_000005.SZ",
        "watch_open_000006.SZ",
    }
    assert _summary(app) == {"入选": 1, "未入选": 0, "不可判断": 2}
    app.button(key="watch_open_000001.SZ").click().run()
    assert _plot(app)

    app.sidebar.text_area(key="watch_symbols").set_value("600000.SH").run()
    assert not app.exception
    assert "600000.SH" in _main_text(app) and "未加载" in _main_text(app)
    assert not app.get("plotly_chart")
    assert not app.dataframe

    app.sidebar.text_area(key="watch_symbols").set_value("000005，000005.sz、600000").run()
    assert not app.error and not app.exception
    assert "未加载：600000" in _main_text(app)
    assert [b.key for b in app.main.button] == ["watch_open_000005.SZ"]
    assert _rendered_statuses(app) == ["不可判断"]


def test_loaded_symbol_without_any_visible_day_is_indeterminate() -> None:
    app = _watchlist()
    app.sidebar.text_area(key="watch_symbols").set_value("000005.SZ").run()
    assert _plot(app)
    app.sidebar.date_input(key="watch_date").set_value(date(2026, 3, 20))
    app.sidebar.text_input(key="watch_cutoff").set_value("2026-03-20T16:00:00+08:00").run()
    assert not app.exception and not app.error
    text = _main_text(app)
    assert _rendered_statuses(app) == ["不可判断"] and "可见" in text
    assert not app.get("plotly_chart")
    assert not app.dataframe


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("watch_cutoff", "2026-04-30T16:00:00"),
        ("watch_cutoff", "2026-04-30T14:59:59+08:00"),
        ("watch_threshold", "-1"),
        ("watch_threshold", "NaN"),
    ],
)
def test_invalid_inputs_remove_previous_charts_and_results(key: str, value: str) -> None:
    app = _watchlist()
    app.sidebar.text_area(key="watch_symbols").set_value("000001.SZ").run()
    assert _plot(app) and len(_details(app)) == 21
    app.sidebar.text_input(key=key).set_value(value).run()
    assert app.error and not app.exception
    assert not app.get("plotly_chart")
    assert not app.dataframe
    assert not _rendered_statuses(app)
    assert "最后可见日期" not in _main_text(app)
