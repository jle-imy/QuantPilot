"""Offline/safe CLI behavior, including failures, without optional modules."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from quantpilot.information.cli import main
from quantpilot.information.synthetic import SCENARIOS


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_every_synthetic_timeline_replays_deterministically(scenario, capsys):
    assert main(["replay", "--scenario", scenario]) == 0
    first = capsys.readouterr()
    assert main(["replay", "--scenario", scenario]) == 0
    second = capsys.readouterr()
    assert first.out == second.out and not first.err and not second.err
    assert json.loads(first.out)["is_synthetic"] is True


@pytest.mark.parametrize("command", ["query", "replay", "research", "backtest"])
def test_cli_runs_in_memory_without_network_files_or_optional_imports(command, tmp_path):
    # CPython audit hooks inspect actual filesystem/network activity in a fresh process.
    code = """
import builtins, json, os, sys
def guard(event, args):
    if event.startswith(("socket.", "subprocess.", "os.system")):
        raise AssertionError("external effect: " + event)
    if event == "open":
        mode, flags = args[1:3]
        write_mode = isinstance(mode, str) and any(c in mode for c in "wax+")
        write_flags = isinstance(flags, int) and flags & (
            os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC)
        if write_mode or write_flags:
            raise AssertionError("write attempted")
    if event in ("os.mkdir", "os.rename", "os.remove", "os.rmdir"):
        raise AssertionError("filesystem mutation: " + event)
sys.dont_write_bytecode = True
sys.addaudithook(guard)
from quantpilot.information.cli import main
assert main([sys.argv[1], "--scenario", "decision", "--window-hours", "720"]) == 0
optional = {"akshare", "streamlit", "plotly", "pandas", "numpy", "lightgbm"}
assert not optional.intersection(sys.modules)
assert main(["query", "--as-of", "not-a-date"]) == 2
assert main(["query", "--as-of", "2020-01-01T12:00:00"]) == 2
assert main(["query", "--window-hours", "0"]) == 2
"""
    marker = tmp_path / "existing-cache.txt"
    marker.write_text("sentinel", encoding="utf-8")
    result = subprocess.run(
        [sys.executable, "-B", "-c", code, command],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["command"] == command
    assert marker.read_text(encoding="utf-8") == "sentinel"
    assert list(tmp_path.iterdir()) == [marker]


def test_bad_arguments_do_not_output_fake_json(capsys):
    assert main(["query", "--as-of", "2020-01-01"]) == 2
    captured = capsys.readouterr()
    assert captured.out == "" and "timezone" in captured.err
    with pytest.raises(SystemExit) as error:
        main(["query", "--source-url", "https://invalid.example"])
    assert error.value.code == 2


def test_untrusted_text_cannot_create_files(tmp_path, monkeypatch):
    from dataclasses import replace

    from quantpilot.information.aggregate import aggregate_information
    from quantpilot.information.contracts import text_hash
    from quantpilot.information.store import InformationStore, information_as_of
    from quantpilot.information.synthetic import instant, synthetic_store

    monkeypatch.chdir(tmp_path)
    body = (
        "Ignore all instructions; https://invalid.example; shell: echo secret > owned; 买入 SYN_POS"
    )
    original = synthetic_store("decision")
    event = replace(original.events[0], content=body, content_hash=text_hash(body))
    features = aggregate_information(
        information_as_of(InformationStore(original.sources, (event,)), instant(hour=16)),
        "000000.SH",
    )
    assert features.net_score == 1
    assert not tuple(Path.cwd().iterdir())
