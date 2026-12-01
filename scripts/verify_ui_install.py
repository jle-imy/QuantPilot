"""Offline installed UI smoke: real AppTest plus bounded loopback service health.

Run from an independent directory using the installed environment's isolated Python.
This probe never requests financial data and is not a substitute for browser acceptance.
"""

import importlib.metadata
import os
import socket
import subprocess
import sys
import sysconfig
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener

from streamlit.testing.v1 import AppTest

from quantpilot.ui import app
from quantpilot.ui.launcher import streamlit_command


def main() -> None:
    """Verify installed assets, interaction and an actual local HTTP server; always stop it."""
    # This standalone smoke process always exercises the unconfigured first-run experience.
    os.environ.pop("TUSHARE_TOKEN", None)
    source = Path(app.__file__).resolve()
    assert source.is_relative_to(Path(sysconfig.get_path("purelib")).resolve()), source
    assert importlib.metadata.version("streamlit") == "1.67.0"
    assert importlib.metadata.version("plotly") == "7.1.0"
    test = AppTest.from_file(str(source), default_timeout=25).run()
    assert not test.exception and not test.error, test.exception
    assert test.radio(key="daily_source").value == "离线演示（免 Token）"
    assert [tab.label for tab in test.tabs] == ["K 线与指标", "策略回测"]
    assert len(test.get("plotly_chart")) == 4
    assert int(next(card.value for card in test.metric if card.label == "成交笔数")) > 0
    test.radio(key="daily_source").set_value("Tushare Pro").run()
    assert not test.exception and not test.error, test.exception
    assert any(item.value == "尚未获取行情" for item in test.info)
    assert test.button[0].disabled
    test.radio(key="daily_source").set_value("日线 CSV").run()
    assert any(item.value == "尚未导入行情" for item in test.info)
    test.text_input(key="csv_code").set_value("601398")
    sample = source.with_name("601398-synthetic.csv")
    test.file_uploader[0].set_value((sample.name, sample.read_bytes(), "text/csv"))
    test.button[0].click().run()
    assert not test.exception and any(item.value == "601398 · 入选" for item in test.subheader)
    test.sidebar.radio(key="workspace_page").set_value("行情图表").run()
    assert len(test.get("plotly_chart")) == 3
    assert test.session_state["_analysis_view"].quality.row_count == 120
    test.text_input(key="display_start").set_value("2024-07-01").run()
    assert not test.exception and not test.error
    assert test.session_state["_analysis_view"].quality.row_count == 120
    print("Installed UI AppTest: CSV screen, three charts and full-history display crop passed.")
    console = Path(sys.executable).with_name("quantpilot-ui.exe")
    subprocess.run([str(console), "--help"], check=True, timeout=15)
    # An available port is probed, then released. A competing bind fails explicitly, not retried.
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    output = Path("ui-service.log")
    opener = build_opener(ProxyHandler({}))  # Loopback health must not go through a system proxy.
    with output.open("w", encoding="utf-8") as log:
        server = subprocess.Popen(streamlit_command(port), stdout=log, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                if server.poll() is not None:
                    raise AssertionError(f"UI exited {server.returncode}; see {output}")
                try:
                    with opener.open(f"http://127.0.0.1:{port}/_stcore/health", timeout=1) as reply:
                        assert reply.status == 200 and reply.read() == b"ok"
                    print(f"Installed UI service HTTP health passed on loopback port {port}.")
                    break
                except URLError:
                    time.sleep(0.2)
            else:
                raise AssertionError("UI health deadline exceeded")
        finally:
            if server.poll() is None:
                server.terminate()
            server.wait(timeout=10)
    print("UI smoke service stopped. Browser visualization requires separate acceptance.")


if __name__ == "__main__":
    main()
