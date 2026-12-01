"""Installed-wheel baseline and actual CPU ML verification, run outside the checkout."""

import argparse
import json
import subprocess
import sys
import sysconfig
from pathlib import Path

from quantpilot.research import dataset as dataset_module
from quantpilot.research.contracts import ModelConfig, ModelKind, ResearchModelError
from quantpilot.research.dataset import build_dataset
from quantpilot.research.runner import run_research
from quantpilot.research.splits import make_expanding_plan
from quantpilot.research.synthetic import synthetic_sources


def main() -> None:
    """Exercise genuine installed models; baseline phase must have no ML distributions."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--without-ml", action="store_true")
    args = parser.parse_args()
    path = Path(dataset_module.__file__).resolve()
    assert path.is_relative_to(Path(sysconfig.get_path("purelib")).resolve())
    assert not {"lightgbm", "numpy", "scipy", "streamlit"}.intersection(sys.modules)
    dataset = build_dataset(synthetic_sources("rule", observations=120))
    plan = make_expanding_plan(dataset, train_dates=50, validation_dates=20, folds=2, test_dates=30)
    configs = (
        ModelConfig(ModelKind.ZERO),
        ModelConfig(ModelKind.MEAN),
        ModelConfig(ModelKind.LIGHTGBM),
    )
    baseline = run_research(dataset, plan)
    assert baseline.as_dict()["is_synthetic"] is True
    if args.without_ml:
        try:
            run_research(dataset, plan, configs)
        except ResearchModelError as exc:
            assert "requirements-ml.lock" in str(exc) and exc.__cause__ is not None
        else:
            raise AssertionError("minimal wheel unexpectedly has ML dependencies")
        assert not {"lightgbm", "numpy", "scipy"}.intersection(sys.modules)
    else:
        first = run_research(dataset, plan, configs)
        second = run_research(dataset, plan, configs)
        assert first.run_id == second.run_id
        assert first.record_json == second.record_json
        assert len(first.as_dict()["folds"]) == 3  # type: ignore[arg-type]
        print("Installed actual CPU LightGBM run and exact same-environment replay passed.")
    console = Path(sys.executable).with_name("quantpilot-research.exe")
    for command in ([str(console)], [sys.executable, "-I", "-m", "quantpilot.research.cli"]):
        result = subprocess.run(
            [*command, "audit", "--observations", "300"],
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        )
        assert json.loads(result.stdout)["source_derived_audit_passed"] is True
        if args.without_ml:
            missing = subprocess.run(
                [*command, "run", "--lightgbm"],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            assert missing.returncode == 8 and not missing.stdout
    print(f"Installed research API/CLI verified from {path}; without_ml={args.without_ml}.")


if __name__ == "__main__":
    main()
