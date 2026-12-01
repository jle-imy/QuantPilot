"""Run the installed synthetic information API/CLI in an independent wheel environment."""

import json
import subprocess
import sys
from pathlib import Path

from quantpilot.information import store as module
from quantpilot.information.aggregate import aggregate_information
from quantpilot.information.store import information_as_of
from quantpilot.information.synthetic import instant, synthetic_store


def main() -> None:
    path = Path(module.__file__).resolve()
    assert "site-packages" in path.parts, path
    store = synthetic_store()
    assert not information_as_of(store, instant(minute=1)).events
    assert (
        aggregate_information(information_as_of(store, instant(minute=5)), "000000.SH").net_score
        == 1
    )
    assert (
        aggregate_information(information_as_of(store, instant(minute=11)), "000000.SH").net_score
        == -1
    )
    assert (
        aggregate_information(
            information_as_of(store, instant(minute=26)), "000000.SH"
        ).withdrawn_count
        == 1
    )
    assert not {"numpy", "pandas", "akshare", "streamlit", "lightgbm"}.intersection(sys.modules)
    console = Path(sys.executable).with_name(
        "quantpilot-information.exe" if sys.platform == "win32" else "quantpilot-information"
    )
    for command in (
        [sys.executable, "-I", "-B", "-m", "quantpilot.information.cli"],
        [str(console)],
    ):
        for action in ("query", "replay", "research", "backtest"):
            completed = subprocess.run(
                [*command, action, "--scenario", "decision", "--window-hours", "720"],
                check=True,
                capture_output=True,
                text=True,
                timeout=60,
            )
            result = json.loads(completed.stdout)
            assert result["is_synthetic"] and result["command"] == action
            if action == "research":
                assert result["training_performed"] is False and len(result["columns"]) == 14
            if action == "backtest":
                assert result["backtest"]["fills"]
        failed = subprocess.run(
            [*command, "query", "--as-of", "2020-01-01"], capture_output=True, text=True, timeout=20
        )
        assert failed.returncode == 2 and failed.stdout == ""
    print(f"Installed offline information API, four module/console commands verified from {path}.")


if __name__ == "__main__":
    main()
