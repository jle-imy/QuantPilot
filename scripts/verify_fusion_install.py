"""Probe the real wheel's strict fusion entry points with and without optional ML."""

import argparse
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

from quantpilot.fusion import contracts


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--without-ml", action="store_true")
    args = parser.parse_args()
    assert "site-packages" in Path(contracts.__file__).resolve().parts
    if args.without_ml:
        assert importlib.util.find_spec("lightgbm") is None
    console = Path(sys.executable).with_name(
        "quantpilot-fusion.exe" if sys.platform == "win32" else "quantpilot-fusion"
    )
    command_args = [
        "run",
        "--models",
        "baselines" if args.without_ml else "lightgbm",
        "--observations",
        "40",
        "--seed",
        "197",
        "--train-dates",
        "20",
        "--validation-dates",
        "10",
        "--folds",
        "1",
        "--test-dates",
        "10",
        "--rounds",
        "3",
    ]
    identities = []
    for command in ([sys.executable, "-I", "-B", "-m", "quantpilot.fusion.cli"], [str(console)]):
        schemas = json.loads(subprocess.check_output([*command, "schemas"], timeout=30))
        assert [len(s["ordered_feature_names"]) for s in schemas["schemas"]] == [7, 7, 14]
        completed = subprocess.run(
            [*command, *command_args], check=True, capture_output=True, text=True, timeout=90
        )
        run = json.loads(completed.stdout)["research"]
        identities.append(run["run_id"])
        assert len(run["folds"]) == 2 and run["test_evaluations_in_protocol"] == 1
        if not args.without_ml:
            assert set(run["folds"][0]["models"]) == {
                "zero",
                "mean",
                "price",
                "information",
                "fusion",
            }
        else:
            missing_args = ["lightgbm" if x == "baselines" else x for x in command_args]
            missing = subprocess.run(
                [*command, *missing_args], capture_output=True, text=True, timeout=60
            )
            assert (
                missing.returncode == 8
                and not missing.stdout
                and "LightGBM unavailable" in missing.stderr
            )
    assert identities[0] == identities[1], "Independent installed module/console results differ"
    assert not {"akshare", "streamlit", "lightgbm", "numpy"}.intersection(sys.modules)
    print(
        "Installed fusion schema/API/module/console and deterministic CPU protocol verified; "
        f"without_ml={args.without_ml}."
    )


if __name__ == "__main__":
    main()
