"""All CLI commands stay offline, side-effect-free and explicit about denial."""

import json
import subprocess
import sys

from quantpilot.governance.cli import main


def test_default_and_denial_have_machine_readable_status(capsys):
    assert main([]) == 0
    assert json.loads(capsys.readouterr().out)["real_access_enabled"] is False
    assert main(["access", "--historical-at", "2010-01-01T00:00:00+00:00"]) == 4
    assert json.loads(capsys.readouterr().out)["decision"]["outcome"] == "deny"
    assert main(["access", "--asset", "unregistered"]) == 2
    output = capsys.readouterr()
    assert output.out == "" and json.loads(output.err)["error"] == "GovernanceError"
    assert main(["--as-of", "2026-11-15"]) == 2
    assert "explicit timezone" in json.loads(capsys.readouterr().err)["message"]
    assert main(["--source-url", "https://invalid.example"]) == 2
    assert json.loads(capsys.readouterr().err)["error"] == "GovernanceError"


def test_all_commands_under_network_file_and_process_guard(tmp_path):
    program = r"""
import contextlib, io, json, os, sys
sys.dont_write_bytecode = True
def guard(event, args):
    if event.startswith(("socket.", "subprocess.", "os.system")):
        raise AssertionError("external operation: " + event)
    if event == "open":
        mode, flags = args[1:3]
        writing = isinstance(mode, str) and any(c in mode for c in "wax+")
        writing |= isinstance(flags, int) and bool(flags & (
            os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC))
        if writing:
            raise AssertionError("file write attempted")
    if event in ("os.mkdir", "os.rename", "os.remove", "os.rmdir"):
        raise AssertionError("filesystem mutation")
sys.addaudithook(guard)
from quantpilot.governance.cli import main
for command in ("sources", "permissions", "access", "report", "lineage", "availability",
                "snapshots", "retention", "delete-preview", "counterexamples", "demo"):
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        assert main([command]) == 0, command
    result = json.loads(output.getvalue())
    assert result["is_synthetic"] and not result["training_performed"]
    if command == "delete-preview":
        assert result["preview"]["executable"] is False
    if command == "counterexamples":
        assert result["all_blocked"]
assert not {"numpy", "pandas", "akshare", "lightgbm", "streamlit"}.intersection(sys.modules)
import socket
try:
    socket.socket()
except AssertionError:
    pass
else:
    raise AssertionError("guard failed")
print("all governance commands passed no-side-effect audit")
"""
    sentinel = tmp_path / "real-cache-sentinel"
    sentinel.write_bytes(b"unchanged")
    result = subprocess.run(
        [sys.executable, "-B", "-c", program],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=90,
    )
    assert result.returncode == 0, result.stderr
    assert "passed" in result.stdout
    assert sentinel.read_bytes() == b"unchanged" and list(tmp_path.iterdir()) == [sentinel]
