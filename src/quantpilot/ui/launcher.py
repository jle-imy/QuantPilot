"""Installed-package entry point for a loopback-only, privacy-configured UI process."""

import argparse
import importlib.util
import os
import re
import socket
import subprocess
import sys
import time
import webbrowser
from collections.abc import Sequence
from contextlib import ExitStack
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread

from quantpilot.screener.terminal_csv import MAX_UPLOAD_MB
from quantpilot.ui.mode import is_public_demo

_MIN_PORT = 1024
_MAX_PORT = 65535


def _validate_port(port: int) -> int:
    if type(port) is not int or not _MIN_PORT <= port <= _MAX_PORT:
        raise ValueError("port must be an integer between 1024 and 65535")
    return port


def resolve_port(preferred: int, *, auto_port: bool = False) -> int:
    """Return preferred when available or auto_port is False; otherwise ask loopback for a port."""
    _validate_port(preferred)
    if not auto_port:
        return preferred
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        try:
            probe.bind(("127.0.0.1", preferred))
            return preferred
        except OSError:
            pass
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as fallback:
        fallback.bind(("127.0.0.1", 0))
        assigned = int(fallback.getsockname()[1])
    return _validate_port(assigned)


def find_app_browser() -> Path | None:
    """Locate a local Chromium browser capable of opening a chromeless --app window."""
    configured = os.environ.get("QUANTPILOT_APP_BROWSER")
    if configured is not None:
        custom = Path(configured.strip())
        if not _local_executable(custom):
            raise ValueError("QUANTPILOT_APP_BROWSER must be an absolute local executable path")
        return custom
    roots = tuple(
        Path(value)
        for key in ("ProgramFiles", "ProgramFiles(x86)", "LocalAppData")
        if (value := os.environ.get(key, "").strip())
    )
    relatives = (
        ("Microsoft", "Edge", "Application", "msedge.exe"),
        ("Google", "Chrome", "Application", "chrome.exe"),
    )
    for root in roots:
        for parts in relatives:
            candidate = root.joinpath(*parts)
            if _local_executable(candidate):
                return candidate
    names = ("msedge", "chrome", "chromium")
    for entry in os.get_exec_path():
        directory = Path(entry)
        if not directory.is_absolute() or directory == Path.cwd():
            continue
        for name in names:
            candidate = directory / (name + ".exe" if os.name == "nt" else name)
            if _local_executable(candidate):
                return candidate
    return None


def _local_executable(path: Path) -> bool:
    if not path.is_absolute() or path.drive.startswith("\\\\"):
        return False
    try:
        resolved = path.resolve(strict=True)
        if os.name == "nt" and (
            resolved.drive.startswith("\\\\") or resolved.suffix.lower() != ".exe"
        ):
            return False
        return resolved.is_file() and os.access(resolved, os.X_OK)
    except (OSError, RuntimeError, ValueError):
        return False


def wait_for_server(
    child: subprocess.Popen[bytes],
    port: int,
    *,
    timeout: float = 30.0,
) -> bool:
    """Require the child's post-bind URL announcement and a direct loopback health reply."""
    _validate_port(port)
    if child.poll() is not None or child.stdout is None:
        return False
    bound = Event()
    pipe = child.stdout
    announcement = f"URL: http://127.0.0.1:{port}".encode("ascii")

    def forward_output() -> None:
        # In the pinned Streamlit, this exact line is emitted only after binding.
        # Drain for the child's lifetime so later output cannot block its server.
        with pipe:
            for line in pipe:
                if line.strip() == announcement:
                    bound.set()
                print(line.decode(errors="replace"), end="", flush=True)

    Thread(target=forward_output, daemon=True, name="quantpilot-startup-output").start()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if child.poll() is not None:
            return False
        if not bound.wait(0.1):
            continue
        conn = HTTPConnection("127.0.0.1", port, timeout=1)
        try:
            conn.request("GET", "/_stcore/health")
            with conn.getresponse() as response:
                if response.status == 200 and response.read(16) == b"ok":
                    return child.poll() is None
        except (HTTPException, OSError):
            pass
        finally:
            conn.close()
        time.sleep(0.15)
    return False


def open_client(url: str, *, app_window: bool) -> None:
    """Open a verified loopback URL in standalone --app mode or the default browser."""
    match = re.fullmatch(r"http://127\.0\.0\.1:([1-9][0-9]{0,4})/?", url)
    if not match:
        raise ValueError("refusing to open a non-loopback UI URL")
    _validate_port(int(match[1]))
    if app_window:
        browser = find_app_browser()
        if browser is not None:
            try:
                subprocess.Popen(
                    [str(browser), f"--app={url}"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                return
            except OSError:
                pass
    webbrowser.open(url, new=1)


def streamlit_command(port: int) -> list[str]:
    """Return an explicit package-relative command without starting a server on import."""
    return _streamlit_command(port, Path(__file__).with_name("app.py"))


def _streamlit_command(port: int, app: Path) -> list[str]:
    _validate_port(port)
    return [
        sys.executable,
        "-I",
        "-u",
        "-m",
        "streamlit",
        "run",
        str(app),
        "--server.address=127.0.0.1",
        f"--server.port={port}",
        "--server.headless=true",
        "--server.fileWatcherType=none",
        f"--server.maxUploadSize={MAX_UPLOAD_MB}",
        "--server.runOnSave=false",
        "--browser.gatherUsageStats=false",
        "--browser.serverAddress=127.0.0.1",
        "--server.enableCORS=true",
        "--server.enableXsrfProtection=true",
        "--theme.base=light",
        "--theme.primaryColor=#087f8c",
        "--theme.font=sans-serif",
    ]


def _public_environment(directory: str) -> dict[str, str]:
    # Streamlit loads user/project secrets and settings before it runs the first page.
    env = {
        name: value
        for name in ("SYSTEMROOT", "WINDIR", "PATH", "COMSPEC", "LANG", "LC_ALL")
        if (value := os.environ.get(name))
    }
    for name in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "TMPDIR"):
        env[name] = directory
    env["QUANTPILOT_PUBLIC_DEMO"] = "1"
    return env


def main(argv: Sequence[str] | None = None) -> int:
    """Run the optional app; Ctrl+C closes the child and leaves all market files untouched."""
    parser = argparse.ArgumentParser(description="QuantPilot 本地研究台 / 单股日线筛选")
    parser.add_argument("--port", type=int, default=8501, help="本地端口，默认8501；占用时另选")
    parser.add_argument(
        "--auto-port", action="store_true", help="首选端口被占用时自动分配空闲本地端口"
    )
    launch_group = parser.add_mutually_exclusive_group()
    launch_group.add_argument(
        "--open-app", action="store_true", help="服务就绪后以独立桌面 App 窗口打开"
    )
    launch_group.add_argument(
        "--open-browser", action="store_true", help="服务就绪后在默认浏览器打开"
    )
    args = parser.parse_args(argv)
    try:
        _validate_port(args.port)
        if args.open_app:
            # Validate an explicit QUANTPILOT_APP_BROWSER override before starting the server.
            find_app_browser()
    except ValueError as exc:
        parser.error(str(exc))
    if any(importlib.util.find_spec(name) is None for name in ("streamlit", "plotly")):
        print(
            "UI 依赖未安装。在项目环境执行 python -m pip install --require-hashes "
            "-r requirements-ui.lock；独立安装可用 python -m pip install 'quantpilot[ui]'。",
            file=sys.stderr,
        )
        return 2
    try:
        port = resolve_port(args.port, auto_port=bool(args.auto_port))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    url = f"http://127.0.0.1:{port}"
    with ExitStack() as stack:
        cwd = None
        env = None
        command = streamlit_command(port)
        if is_public_demo():
            cwd = stack.enter_context(TemporaryDirectory(prefix="quantpilot-public-"))
            env = _public_environment(cwd)
            app = Path(cwd) / "public_app.py"
            app.write_text("from quantpilot.ui.app import main\nmain()\n", encoding="utf-8")
            command = _streamlit_command(port, app)
        open_window = args.open_app or args.open_browser
        if open_window:
            command.extend(["--logger.hideWelcomeMessage=false", "--server.baseUrlPath="])
        else:
            print(f"QuantPilot: {url}  |  Ctrl+C 关闭", flush=True)
        child = subprocess.Popen(
            command, cwd=cwd, env=env, stdout=subprocess.PIPE if open_window else None
        )
        try:
            if open_window:
                if not wait_for_server(child, port) or child.poll() is not None:
                    print("启动失败：子进程未确认绑定端口并通过健康检查。", file=sys.stderr)
                    return child.poll() or 1
                open_client(url, app_window=bool(args.open_app))
            return child.wait()
        except KeyboardInterrupt:
            try:
                return child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                return 130
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()


if __name__ == "__main__":
    raise SystemExit(main())
