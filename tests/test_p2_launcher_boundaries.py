"""Regression checks for desktop startup ownership and Windows script boundaries."""

import io
import os
import shutil
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

from quantpilot.ui import launcher

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def test_open_client_accepts_only_a_literal_loopback_origin(monkeypatch):
    open_url = Mock()
    monkeypatch.setattr(launcher.webbrowser, "open", open_url)
    for url in (
        "http://127.0.0.1:",
        "http://127.0.0.1:80",
        "http://127.0.0.1:65536",
        "http://127.0.0.1:8501@localhost",
        "http://127.0.0.1:8501/extra",
        "https://127.0.0.1:8501",
    ):
        with pytest.raises(ValueError):
            launcher.open_client(url, app_window=False)
    open_url.assert_not_called()
    launcher.open_client("http://127.0.0.1:8501/", app_window=False)
    open_url.assert_called_once_with("http://127.0.0.1:8501/", new=1)


def test_port_is_not_probed_before_the_child_announces_its_own_bind(monkeypatch):
    child = Mock(stdout=io.BytesIO(b"URL: http://127.0.0.1:8502\n"))
    child.poll.return_value = None
    connection = Mock()
    monkeypatch.setattr(launcher, "HTTPConnection", connection)
    assert not launcher.wait_for_server(child, 8501, timeout=0.04)
    connection.assert_not_called()


def test_health_timeout_reaps_the_unready_child(monkeypatch):
    child = Mock()
    child.poll.return_value = None
    monkeypatch.setattr(launcher.subprocess, "Popen", lambda *a, **kw: child)
    monkeypatch.setattr(launcher, "wait_for_server", lambda *a: False)
    monkeypatch.delenv("QUANTPILOT_PUBLIC_DEMO", raising=False)
    window = Mock()
    monkeypatch.setattr(launcher, "open_client", window)
    assert launcher.main(["--open-browser"]) != 0
    child.terminate.assert_called_once()
    child.wait.assert_called_once()
    window.assert_not_called()


@pytest.mark.skipif(os.name != "nt", reason="Windows executable resolution")
def test_browser_override_requires_an_absolute_native_executable(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "browser.exe").touch()
    batch = tmp_path / "browser.cmd"
    batch.touch()
    for bad in ("browser.exe", str(batch), str(tmp_path), " "):
        monkeypatch.setenv("QUANTPILOT_APP_BROWSER", bad)
        with pytest.raises(ValueError, match="QUANTPILOT_APP_BROWSER"):
            launcher.find_app_browser()


def test_public_child_gets_its_own_home_config_and_script(tmp_path, monkeypatch):
    monkeypatch.setenv("TUSHARE_TOKEN", "synthetic-only")
    monkeypatch.setenv("STREAMLIT_SECRETS_FILES", str(tmp_path / "synthetic-secrets.toml"))
    monkeypatch.setenv("QUANTPILOT_PUBLIC_DEMO", "1")
    calls = []

    def start(command, *, cwd, env, stdout):
        calls.append(Path(cwd))
        assert "TUSHARE_TOKEN" not in env and "STREAMLIT_SECRETS_FILES" not in env
        assert env["HOME"] == env["USERPROFILE"] == cwd
        assert env["QUANTPILOT_PUBLIC_DEMO"] == "1"
        app = Path(command[command.index("run") + 1])
        assert app.is_file() and app.parent == Path(cwd)
        return Mock(wait=lambda: 0, poll=lambda: 0)

    monkeypatch.setattr(launcher.subprocess, "Popen", start)
    assert launcher.main([]) == 0
    assert len(calls) == 1 and not calls[0].exists()
    assert os.environ["TUSHARE_TOKEN"] == "synthetic-only"


@pytest.mark.skipif(os.name != "nt", reason="Windows launcher scripts")
def test_public_powershell_skips_saved_credentials_and_uses_isolated_python(tmp_path):
    root = tmp_path / "演示 [test] & space!"
    scripts = root / "scripts"
    scripts.mkdir(parents=True)
    shutil.copyfile(SCRIPTS / "run-ui.ps1", scripts / "run-ui.ps1")
    # A disposable interpreter with a minimal observer in its own site-packages.
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", root / ".venv"], check=True)
    package = root / ".venv" / "Lib" / "site-packages" / "quantpilot" / "ui"
    package.mkdir(parents=True)
    (package / "launcher.py").write_text(
        "import os, sys\n"
        "assert sys.flags.isolated and os.environ['QUANTPILOT_PUBLIC_DEMO'] == '1'\n"
        "assert 'TUSHARE_TOKEN' not in os.environ and 'QUANTPILOT_PROJECT_ROOT' not in os.environ\n"
        "assert 'QUANTPILOT_WATCHLIST_DIR' not in os.environ\n"
        "print('PUBLIC_PROCESS_OK')\n",
        encoding="utf-8",
    )
    prefs = root / "data" / "preferences"
    prefs.mkdir(parents=True)
    (prefs / "tushare-token.dpapi").write_bytes(b"synthetic invalid fixture")
    env = {**os.environ, "QUANTPILOT_PUBLIC_DEMO": "unexpected", "PYTHONPATH": str(tmp_path)}
    for token in ("", "synthetic-env-value"):
        env["TUSHARE_TOKEN"] = token
        result = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                scripts / "run-ui.ps1",
            ],
            cwd=tmp_path,
            env=env,
            capture_output=True,
            timeout=20,
            check=True,
        )
        assert result.stdout.strip() == b"PUBLIC_PROCESS_OK"


@pytest.mark.skipif(os.name != "nt", reason="Windows shortcut destinations")
@pytest.mark.parametrize("name", ["../other", "nested/name", "NUL", "two:names"])
def test_shortcut_name_is_a_single_file_in_the_selected_directory(tmp_path, name):
    output = tmp_path / "shortcuts"
    result = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            SCRIPTS / "create-shortcut.ps1",
            "-DestinationDirectory",
            output,
            "-ShortcutName",
            name,
        ],
        capture_output=True,
        timeout=20,
    )
    assert result.returncode != 0 and b"ShortcutName" in result.stderr
    assert list(tmp_path.iterdir()) == []
