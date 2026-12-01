"""Exercise the default single-stock page with real uploaded bytes and Streamlit reruns."""

from datetime import date
from pathlib import Path

from streamlit.testing.v1 import AppTest

from quantpilot.ui import app as ui_app

APP = Path(ui_app.__file__).resolve()
SAMPLE = APP.with_name("601398-synthetic.csv").read_bytes()


def _upload(app: AppTest, data: bytes) -> None:
    app.file_uploader[0].set_value(("export.csv", data, "text/csv"))
    app.button[0].click().run()
    assert not app.exception


def test_import_change_threshold_append_and_replay() -> None:
    app = AppTest.from_file(str(APP), default_timeout=30).run()
    app.radio(key="daily_source").set_value("日线 CSV").run()
    assert any(i.value == "尚未导入行情" for i in app.info)
    assert len(app.file_uploader) == 1 and not app.metric
    app.text_input(key="csv_code").set_value("601398").run()
    _upload(app, SAMPLE)
    assert not app.error and any(i.value == "601398 · 入选" for i in app.subheader)
    assert any("合成示例" in i.value and "数据最新日期 2026-03-27" in i.value for i in app.caption)
    expected = ["12", "10.1", "1000", "1000"]
    assert [i.value for i in app.metric] == expected
    app.text_input(key="csv_min_amount").set_value("1001").run()
    assert any(i.value == "601398 · 未入选" for i in app.subheader)
    assert any("成交额中位数低于门槛" in i.value for i in app.info)
    app.text_input(key="csv_min_amount").set_value("1000")
    app.date_input(key="csv_cutoff").set_value(date(2026, 3, 26)).run()
    assert any(i.value == "601398 · 不可判断" for i in app.subheader)
    assert any("19/20" in i.value for i in app.info)
    app.date_input(key="csv_cutoff").set_value(date(2026, 3, 27)).run()
    new = SAMPLE.splitlines()[0] + "\n601398,2026-03-30,8,0,合成示例".encode()
    _upload(app, new)
    assert app.date_input(key="csv_cutoff").value == date(2026, 3, 27)
    assert [i.value for i in app.metric] == expected
    app.date_input(key="csv_cutoff").set_value(date(2026, 3, 30)).run()
    assert any(i.value == "601398 · 未入选" for i in app.subheader)
    _upload(app, new.replace(b",8,0,", b",7,0,"))
    assert app.error and "冲突" in app.error[0].value and not app.metric
    _upload(app, new)
    assert not app.error and app.metric[0].value == "8"
    assert app.date_input(key="csv_cutoff").value == date(2026, 3, 30)
    app.date_input(key="csv_cutoff").set_value(date(2026, 3, 27)).run()
    app.sidebar.radio(key="workspace_page").set_value("行情图表").run()
    app.sidebar.radio(key="workspace_page").set_value("单股日线筛选").run()
    assert app.date_input(key="csv_cutoff").value == date(2026, 3, 27)
    assert [i.value for i in app.metric] == expected
    app.text_input(key="csv_code").set_value("000001").run()
    assert not app.metric and any(i.value == "尚未导入行情" for i in app.info)
