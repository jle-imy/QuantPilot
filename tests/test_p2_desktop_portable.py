"""Verify standalone app-window launch helpers, public demo isolation and shortcut scripts."""

from __future__ import annotations

import os
import socket
import subprocess
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from quantpilot.errors import DataValidationError
from quantpilot.ui import app as ui_app
from quantpilot.ui import launcher
from quantpilot.ui.personal_save import is_public_demo, personal_store

_REPO_ROOT = Path(__file__).resolve().parents[1]
_APP_FILE = str(Path(ui_app.__file__).resolve())


def test_launcher_port_resolution_browser_discovery_and_crash_guard(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    assert launcher.resolve_port(8765, auto_port=False) == 8765
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as occupied:
        occupied.bind(("127.0.0.1", 0))
        occupied.listen(1)
        busy_port = int(occupied.getsockname()[1])
        reassigned = launcher.resolve_port(busy_port, auto_port=True)
        assert 1024 <= reassigned <= 65535
        assert reassigned != busy_port

    fake_edge = tmp_path / "msedge.exe"
    fake_edge.write_bytes(b"stub")
    monkeypatch.setenv("QUANTPILOT_APP_BROWSER", str(fake_edge))
    assert launcher.find_app_browser() == fake_edge

    monkeypatch.setenv("QUANTPILOT_APP_BROWSER", str(tmp_path / "missing.exe"))
    with pytest.raises(ValueError, match="QUANTPILOT_APP_BROWSER"):
        launcher.find_app_browser()
    with pytest.raises(SystemExit) as bad_browser_exit:
        launcher.main(["--open-app"])
    assert bad_browser_exit.value.code == 2

    monkeypatch.delenv("QUANTPILOT_APP_BROWSER", raising=False)
    with pytest.raises(SystemExit) as mutually_exclusive:
        launcher.main(["--open-app", "--open-browser"])
    assert mutually_exclusive.value.code == 2

    with pytest.raises(ValueError, match="non-loopback"):
        launcher.open_client("http://example.com:8501", app_window=False)

    launched: list[list[str]] = []
    fallback_urls: list[str] = []
    monkeypatch.setenv("QUANTPILOT_APP_BROWSER", str(fake_edge))
    monkeypatch.setattr(
        launcher.subprocess,
        "Popen",
        lambda cmd, **kwargs: launched.append(list(cmd)),
    )
    monkeypatch.setattr(launcher.webbrowser, "open", lambda url, new=1: fallback_urls.append(url))
    launcher.open_client("http://127.0.0.1:8501", app_window=True)
    assert launched == [[str(fake_edge), "--app=http://127.0.0.1:8501"]]
    assert fallback_urls == []

    monkeypatch.delenv("QUANTPILOT_APP_BROWSER", raising=False)
    monkeypatch.setattr(launcher, "find_app_browser", lambda: None)
    launcher.open_client("http://127.0.0.1:8501", app_window=True)
    assert fallback_urls == ["http://127.0.0.1:8501"]


def test_launcher_never_opens_client_when_server_process_exits_early(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _ExitedProcess:
        def poll(self) -> int:
            return 17

        def wait(self, timeout: float | None = None) -> int:
            return 17

    opened: list[str] = []
    monkeypatch.delenv("QUANTPILOT_APP_BROWSER", raising=False)
    monkeypatch.setattr(launcher.importlib.util, "find_spec", lambda name: object())
    monkeypatch.setattr(launcher.subprocess, "Popen", lambda cmd, **kwargs: _ExitedProcess())
    monkeypatch.setattr(launcher, "open_client", lambda url, *, app_window: opened.append(url))
    assert launcher.main(["--port", "8765", "--open-browser"]) == 17
    assert opened == []


def test_public_demo_mode_is_fail_closed_and_blocks_server_persistence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("QUANTPILOT_PUBLIC_DEMO", raising=False)
    assert is_public_demo() is False
    for disabled in ("0", "false", "False", "no"):
        monkeypatch.setenv("QUANTPILOT_PUBLIC_DEMO", disabled)
        assert is_public_demo() is False
    for enabled in ("", "  ", "1", "true", "TRUE", "yes", "on", "unexpected-token"):
        monkeypatch.setenv("QUANTPILOT_PUBLIC_DEMO", enabled)
        assert is_public_demo() is True
        with pytest.raises(DataValidationError, match="公开只读演示模式"):
            personal_store()


def test_public_demo_ui_hides_host_token_sqlite_and_arbitrary_cache_paths(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("QUANTPILOT_PUBLIC_DEMO", "1")
    monkeypatch.setenv("TUSHARE_TOKEN", "host-secret-token")
    monkeypatch.setenv("QUANTPILOT_PROJECT_ROOT", str(tmp_path))

    app = AppTest.from_file(_APP_FILE, default_timeout=30).run()
    assert not app.exception and not app.error
    assert app.radio(key="daily_source").value == "离线演示（免 Token）"

    app.radio(key="daily_source").set_value("Tushare Pro").run()
    assert not app.exception and not app.error
    assert any("公开只读演示模式" in item.value for item in app.info)
    assert [item.key for item in app.checkbox] == []

    app.radio(key="daily_source").set_value("日线 CSV").run()
    csv_bytes = (
        b"ts_code,trade_date,open,high,low,close,volume_shares,amount_cny\n"
        b"600000.SH,2026-03-02,10,11,9,10.5,1000,10500\n"
    )
    app.text_input(key="csv_code").set_value("600000.SH")
    app.file_uploader[0].set_value(("demo.csv", csv_bytes, "text/csv"))
    app.button[0].click().run()
    assert not app.exception and not app.error
    assert all("保存到本机私有股票池" not in exp.label for exp in app.expander)
    assert not (tmp_path / "data" / "personal" / "market.sqlite3").exists()

    app.sidebar.radio(key="workspace_page").set_value("自选股筛选").run()
    assert not app.exception and not app.error
    assert all("保存到本机" not in exp.label for exp in app.sidebar.expander)
    app.radio(key="watch_source").set_value("本机私有股票池 SQLite").run()
    assert any("公开只读演示模式" in item.value for item in app.info)

    app.sidebar.radio(key="workspace_page").set_value("组合选股与轮动回测").run()
    app.radio(key="rot_source").set_value("本机私有股票池 SQLite").run()
    assert not app.exception and not app.error
    assert any("公开只读演示模式" in item.value for item in app.info)

    app.sidebar.radio(key="workspace_page").set_value("行情图表").run()
    app.sidebar.selectbox(key="source_mode").set_value("现有本地缓存（只读）").run()
    assert not app.exception and not app.error
    assert any("公开只读演示模式" in item.value for item in app.info)
    assert [item.key for item in app.sidebar.text_input if item.key == "cache_root"] == []


@pytest.mark.skipif(os.name != "nt", reason="Windows shortcut and PowerShell launcher check")
def test_create_shortcut_and_run_ui_flag_validation_in_temp_directory(tmp_path: Path) -> None:
    dest_dir = tmp_path / "桌面 快捷方式"
    create_script = _REPO_ROOT / "scripts" / "create-shortcut.ps1"
    inspect_script = tmp_path / "inspect_lnk.ps1"
    inspect_script.write_text(
        "[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)\n"
        "$shell = New-Object -ComObject WScript.Shell\n"
        "$lnk = $shell.CreateShortcut($args[0])\n"
        "Write-Output $lnk.TargetPath\n"
        "Write-Output $lnk.Arguments\n"
        "Write-Output $lnk.WorkingDirectory\n"
        "Write-Output $lnk.WindowStyle\n",
        encoding="utf-8",
    )
    subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(create_script),
            "-DestinationDirectory",
            str(dest_dir),
            "-ShortcutName",
            "QuantPilot Test",
        ],
        check=True,
        capture_output=True,
        timeout=20,
    )
    lnk_path = dest_dir / "QuantPilot Test.lnk"
    assert lnk_path.is_file() and lnk_path.name == "QuantPilot Test.lnk"
    lines = (
        subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(inspect_script),
                str(lnk_path),
            ],
            check=True,
            capture_output=True,
            encoding="utf-8",
            timeout=20,
        )
        .stdout.strip()
        .splitlines()
    )
    assert lines[0].lower().endswith("powershell.exe")
    assert "-AutoPort -OpenApp" in lines[1]
    assert Path(lines[2]).resolve() == _REPO_ROOT.resolve()
    assert lines[3] == "7"

    conflict = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(_REPO_ROOT / "scripts" / "run-ui.ps1"),
            "-OpenApp",
            "-OpenBrowser",
        ],
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert conflict.returncode != 0
    assert "OpenApp" in conflict.stderr
