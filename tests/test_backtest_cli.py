"""Offline CLI boundaries and fixed scenario comparisons through real integration paths."""

import json
import subprocess
import sys

import pytest

from quantpilot.backtest.cli import main
from quantpilot.backtest.scenarios import run_scenario


def test_cli_summary_and_explicit_full_records(capsys):
    assert main(["run", "--scenario", "partial", "--observations", "120"]) == 0
    record = json.loads(capsys.readouterr().out)
    assert record["is_synthetic"] is True
    assert len(record["comparison"]) == 2 and "runs" not in record
    assert record["comparison"][1]["metrics"]["fills"] == 1
    assert record["comparison"][1]["metrics"]["unfilled_orders"] == 1
    assert main(["run", "--scenario", "no_fill", "--observations", "120", "--details"]) == 0
    record = json.loads(capsys.readouterr().out)
    assert not record["runs"][1]["fills"]
    assert record["runs"][1]["orders"][0]["status"] == "expired"


@pytest.mark.parametrize(
    "args",
    [["run", "--observations", "119"], ["run", "--observations", "501"], ["run", "--lightgbm"]],
)
def test_cli_validation_failure_has_no_success_stdout(args, capsys):
    assert main(args) == 2
    captured = capsys.readouterr()
    assert not captured.out and captured.err


def test_cost_and_slippage_sensitivity_use_same_prices_and_reduce_equity():
    base = run_scenario("noise", observations=120)[1]
    cost = run_scenario("high_cost", observations=120)[1]
    slip = run_scenario("slippage", observations=120)[1]
    assert base.input_hash == cost.input_hash == slip.input_hash
    assert cost.ledger.cumulative_fees > base.ledger.cumulative_fees
    assert slip.fills[0].slippage_cost > base.fills[0].slippage_cost
    assert cost.curve[-1].equity < base.curve[-1].equity
    assert slip.curve[-1].equity < base.curve[-1].equity


@pytest.mark.parametrize(
    "arguments,expected_code",
    [
        (["run", "--scenario", "prediction", "--observations", "120"], 0),
        (["run", "--scenario", "noise", "--observations", "120"], 0),
        (["run", "--scenario", "prediction", "--observations", "119"], 2),
    ],
)
def test_module_from_other_cwd_no_files_network_optional_imports(
    tmp_path, arguments, expected_code
):
    # -B prevents bytecode writes. Windows platform detection opens only its null device.
    cache = tmp_path / "cache"
    cache.mkdir()
    sentinel = cache / "sentinel.json"
    sentinel.write_bytes(b'{"private_cache":"unchanged"}\n')
    before_bytes = sentinel.read_bytes()
    before_stat = sentinel.stat()
    before_paths = sorted(path.relative_to(tmp_path) for path in tmp_path.rglob("*"))
    script = r"""
import importlib.abc, json, os, sys
class BlockOptional(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.split('.')[0] in (
            'akshare','streamlit','plotly','numpy','pandas','lightgbm','scipy','narwhals','sklearn'
        ):
            raise RuntimeError('unexpected optional import: '+fullname)
        return None
sys.meta_path.insert(0,BlockOptional())
def audit(event,args):
    if event in (
        'socket.connect','socket.bind','socket.getaddrinfo','socket.gethostbyname',
        'os.mkdir','os.remove','os.rename','os.rmdir'
    ):
        raise RuntimeError('unexpected side effect: '+event)
    if event == 'open' and isinstance(args[2],int):
        if args[2] & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC):
            if args[0] == os.devnull and not args[2] & (os.O_CREAT | os.O_TRUNC | os.O_APPEND):
                return
            raise RuntimeError('unexpected write: '+repr(args))
sys.addaudithook(audit)
# Verify the exception does not permit ordinary file creation or cache overwrites.
for path in ('should-not-exist.txt', os.path.join('cache','sentinel.json')):
    try:
        os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC)
    except RuntimeError as exc:
        assert 'unexpected write' in str(exc)
    else:
        raise AssertionError('file write escaped audit hook')
from quantpilot.backtest.cli import main
raise SystemExit(main(json.loads(sys.argv[1])))
"""
    outputs = []
    for _ in range(2):
        completed = subprocess.run(
            [sys.executable, "-I", "-B", "-c", script, json.dumps(arguments)],
            cwd=tmp_path,
            text=True,
            capture_output=True,
            check=False,
            timeout=30,
        )
        assert completed.returncode == expected_code, completed.stderr
        if expected_code == 0:
            assert json.loads(completed.stdout)["is_synthetic"]
            assert not completed.stderr
        else:
            assert not completed.stdout
            assert "observations must be an integer in [120, 500]" in completed.stderr
        outputs.append(completed.stdout)
        assert sentinel.read_bytes() == before_bytes
        assert sentinel.stat().st_mtime_ns == before_stat.st_mtime_ns
        assert sorted(path.relative_to(tmp_path) for path in tmp_path.rglob("*")) == before_paths
    assert outputs[0] == outputs[1]
