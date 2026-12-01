"""Probe real wheel imports and module/console CLI, with and without optional ML."""

import argparse
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

from quantpilot.backtest import engine
from quantpilot.backtest.scenarios import run_scenario


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--without-ml", action="store_true")
    args = parser.parse_args()
    path = Path(engine.__file__).resolve()
    assert "site-packages" in path.parts, path
    if args.without_ml:
        assert importlib.util.find_spec("lightgbm") is None
    results = run_scenario("prediction", observations=120, lightgbm=not args.without_ml)
    assert results == run_scenario("prediction", observations=120, lightgbm=not args.without_ml)
    assert not results[0].fills and results[1].fills
    if args.without_ml:
        assert not any(
            name in sys.modules for name in ("numpy", "pandas", "lightgbm", "akshare", "streamlit")
        )
    console = Path(sys.executable).with_name(
        "quantpilot-backtest.exe" if sys.platform == "win32" else "quantpilot-backtest"
    )
    for command in ([sys.executable, "-I", "-m", "quantpilot.backtest.cli"], [str(console)]):
        completed = subprocess.run(
            [*command, "run", "--observations", "120"],
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert json.loads(completed.stdout)["is_synthetic"] is True
        if args.without_ml:
            missing = subprocess.run(
                [
                    *command,
                    "run",
                    "--scenario",
                    "prediction",
                    "--lightgbm",
                    "--observations",
                    "120",
                ],
                check=False,
                capture_output=True,
                text=True,
                timeout=30,
            )
            assert missing.returncode == 8 and not missing.stdout
    print(f"Installed backtest API/CLI verified from {path}; without_ml={args.without_ml}.")


if __name__ == "__main__":
    main()
