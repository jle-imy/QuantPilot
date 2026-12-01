"""Verify installed M9 module/console, negative gates and a real stdlib baseline fit."""

import json
import subprocess
import sys
from pathlib import Path

from quantpilot.data.contracts import DateRange
from quantpilot.governance import adapters
from quantpilot.governance.adapters import fit_governed_model
from quantpilot.governance.contracts import IntendedUse
from quantpilot.governance.lineage import audit_lineage
from quantpilot.governance.synthetic import DEMO_AS_OF, make_demo
from quantpilot.research.contracts import ModelConfig, ModelKind


def main() -> None:
    path = Path(adapters.__file__).resolve()
    assert "site-packages" in path.parts, path
    demo = make_demo(scenario="noise")
    bars = demo.sources[0].data.bars
    fitted = fit_governed_model(
        demo.sources,
        demo.price_bindings,
        demo.context,
        DEMO_AS_OF,
        train_start=bars[0].trade_date,
        evaluation_range=DateRange(bars[20].trade_date, bars[29].trade_date),
        config=ModelConfig(ModelKind.MEAN),
    )
    assert audit_lineage(
        fitted.lineage, demo.context, fitted.artifact_id, IntendedUse.DISPLAY, DEMO_AS_OF
    ).allowed
    assert not {"numpy", "pandas", "akshare", "lightgbm", "streamlit"}.intersection(sys.modules)
    console = Path(sys.executable).with_name(
        "quantpilot-governance.exe" if sys.platform == "win32" else "quantpilot-governance"
    )
    for command in (
        [sys.executable, "-I", "-B", "-m", "quantpilot.governance.cli"],
        [str(console)],
    ):
        for action in ("sources", "access", "lineage", "delete-preview", "counterexamples", "demo"):
            done = subprocess.run(
                [*command, action], check=True, capture_output=True, text=True, timeout=60
            )
            result = json.loads(done.stdout)
            assert result["is_synthetic"] and not result["training_performed"]
            if action == "counterexamples":
                assert result["all_blocked"]
        denied = subprocess.run(
            [*command, "access", "--historical-at", "2010-01-01T00:00:00+00:00"],
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert denied.returncode == 4 and json.loads(denied.stdout)["decision"]["outcome"] == "deny"
        invalid = subprocess.run(
            [*command, "access", "--asset", "unknown"], capture_output=True, text=True, timeout=30
        )
        assert invalid.returncode == 2 and invalid.stdout == "" and json.loads(invalid.stderr)
    print(f"Verified installed M9 governance, scoped lineage, baseline fit and CLI from {path}.")


if __name__ == "__main__":
    main()
