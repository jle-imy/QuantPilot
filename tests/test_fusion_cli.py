"""Offline CLI, no optional import by default, and actual CPU training without persistence."""

import json
import subprocess
import sys

import pytest

from quantpilot.fusion.cli import main


def test_default_is_schema_only(capsys):
    assert main([]) == 0
    output = json.loads(capsys.readouterr().out)
    assert [len(s["ordered_feature_names"]) for s in output["schemas"]] == [7, 7, 14]
    with pytest.raises(SystemExit) as error:
        main(["run"])
    assert error.value.code == 2


@pytest.mark.parametrize("models", ["baselines", "lightgbm"])
def test_actual_cli_blocks_network_and_writes_including_failure_paths(models, tmp_path):
    code = """
import json, os, sys
sys.dont_write_bytecode = True
def guard(event, args):
    # CPython platform.system() uses this exact local Windows version probe.
    if event == "subprocess.Popen" and os.name == "nt":
        executable, command, cwd, env = args
        expected = os.path.join(os.environ["SystemRoot"], "system32", "cmd.exe")
        if executable == expected and command == expected + ' /c "ver"' and cwd is env is None:
            return
    if event.startswith(("socket.", "subprocess.", "os.system")) and event != "socket.gethostname":
        raise AssertionError("external access: " + event)
    if event == "open":
        mode, flags = args[1:3]
        writing = isinstance(mode, str) and any(c in mode for c in "wax+")
        writing |= isinstance(flags, int) and bool(flags & (
            os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC))
        if writing:
            if args[0] == os.devnull and not flags & (os.O_CREAT | os.O_TRUNC | os.O_APPEND):
                return
            raise AssertionError("file write attempted")
    if event in ("os.mkdir", "os.rename", "os.remove", "os.rmdir"):
        raise AssertionError("file mutation: " + event)
sys.addaudithook(guard)
from quantpilot.fusion.cli import main
assert main(["run", "--models", sys.argv[1], "--observations", "40", "--seed", "127",
             "--train-dates", "20", "--validation-dates", "10", "--folds", "1",
             "--test-dates", "10", "--rounds", "3"]) == 0
assert not {"akshare", "streamlit", "plotly"}.intersection(sys.modules)
if sys.argv[1] == "baselines":
    assert not {"lightgbm", "numpy", "pandas"}.intersection(sys.modules)
assert main(["dataset", "--observations", "1"]) == 2
assert main(["run", "--models", "baselines", "--rounds", "999"]) == 2
import socket
try:
    socket.socket()
except AssertionError as error:
    assert "external access" in str(error)
else:
    raise AssertionError("network guard was bypassed")
try:
    open("unexpected-output", "w")
except AssertionError as error:
    assert "write attempted" in str(error)
else:
    raise AssertionError("file guard was bypassed")
import subprocess
try:
    subprocess.run([sys.executable, "-c", "print('unexpected')"])
except AssertionError as error:
    assert "external access" in str(error)
else:
    raise AssertionError("command guard was bypassed")
"""
    marker = tmp_path / "cache-sentinel"
    marker.write_bytes(b"unchanged")
    completed = subprocess.run(
        [sys.executable, "-B", "-c", code, models],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=90,
    )
    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout)["research"]["test_evaluations_in_protocol"] == 1
    assert marker.read_bytes() == b"unchanged" and list(tmp_path.iterdir()) == [marker]


def test_invalid_input_no_success_json(capsys):
    assert main(["dataset", "--observations", "0"]) == 2
    result = capsys.readouterr()
    assert result.out == "" and "observations" in result.err
    with pytest.raises(SystemExit):
        main(["run", "--models", "lightgbm", "--source-url", "https://invalid.example"])
