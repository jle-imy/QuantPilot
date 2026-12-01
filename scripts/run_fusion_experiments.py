"""Seal the ten frozen M8 synthetic ablations in one new explicit .tools directory."""

import argparse
import ctypes
import json
import os
import platform
from ctypes import wintypes
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from time import perf_counter

from quantpilot.fusion.contracts import DISCLAIMER
from quantpilot.fusion.runner import DEFAULT_CONFIG, audit_ablation, run_ablation
from quantpilot.fusion.synthetic import GENERATOR_VERSION, SCENARIOS, synthetic_dataset
from quantpilot.research.contracts import canonical_json
from quantpilot.research.splits import make_expanding_plan


def write_new(path: Path, record: object) -> None:
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(canonical_json(record) + "\n")


def memory_snapshot() -> dict[str, int] | None:
    """Read Windows process memory; lifetime peak is not a per-scenario peak."""
    if os.name != "nt":
        return None

    class Counters(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
            ("PrivateUsage", ctypes.c_size_t),
        ]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    psapi = ctypes.WinDLL("psapi", use_last_error=True)
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    psapi.GetProcessMemoryInfo.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(Counters),
        wintypes.DWORD,
    ]
    psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
    counters = Counters()
    counters.cb = ctypes.sizeof(counters)
    if not psapi.GetProcessMemoryInfo(
        kernel.GetCurrentProcess(), ctypes.byref(counters), counters.cb
    ):
        raise ctypes.WinError(ctypes.get_last_error())
    return {
        "working_set_bytes": counters.WorkingSetSize,
        "process_lifetime_peak_working_set_bytes": counters.PeakWorkingSetSize,
        "private_commit_bytes": counters.PrivateUsage,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    output = args.output.resolve()
    tools = (root / ".tools").resolve()
    if output == tools or not output.is_relative_to(tools) or output.exists():
        parser.error("output must be a new directory strictly within project .tools")
    # No CLI knobs: changing this protocol requires a new pre-test specification.
    files = sorted((root / "src").rglob("*.py")) + [
        Path(__file__).resolve(),
        root / "docs/M8_EXPERIMENT_SPEC.md",
    ]
    protocol = {
        "schema": "quantpilot.m8-protocol.v1",
        "disclaimer": DISCLAIMER,
        "generator": GENERATOR_VERSION,
        "scenarios": SCENARIOS,
        "seed": 20261114,
        "observations": 360,
        "horizon": 1,
        "train_dates": 180,
        "validation_dates": 40,
        "folds": 3,
        "test_dates": 60,
        "config": DEFAULT_CONFIG,
        "python": platform.python_version(),
        "source_sha256": {
            path.relative_to(root).as_posix(): sha256(path.read_bytes()).hexdigest()
            for path in files
        },
        "created_at": datetime.now(UTC),
    }
    output.mkdir(parents=True, exist_ok=False)
    write_new(output / "protocol.json", protocol)
    cases = []
    for scenario in SCENARIOS:
        print(f"{scenario}: building frozen synthetic inputs", flush=True)
        started = perf_counter()
        memory_before = memory_snapshot()
        try:
            dataset = synthetic_dataset(scenario)
            build_seconds = perf_counter() - started
            plan = make_expanding_plan(
                dataset.information.base,
                train_dates=180,
                validation_dates=40,
                folds=3,
                test_dates=60,
            )
            print(f"{scenario}: paired validation, then one final-test evaluation", flush=True)
            run = run_ablation(dataset, plan)
            # Only re-predict immutable models and reconstruct records; no new native fit.
            audit_ablation(dataset, plan, run)
            diagnostics = {
                "build_seconds": build_seconds,
                "total_seconds_including_record_audit": perf_counter() - started,
                "training_seconds": dict(run.training_seconds),
                "memory_before": memory_before,
                "memory_after": memory_snapshot(),
                "memory_scope": "Windows current-process snapshots; peak is lifetime, not per-case",
            }
            record = run.as_dict()
            full = {"scenario": scenario, "research": record, "diagnostics": diagnostics}
            destination = output / f"{scenario}.json"
            write_new(destination, full)
            cases.append(
                {
                    "scenario": scenario,
                    "dataset_hash": record["dataset_hash"],
                    "run_id": run.run_id,
                    "artifact_sha256": sha256(destination.read_bytes()).hexdigest(),
                    "semantic_audit": "passed; frozen-model re-prediction, no native retraining",
                    "validation_summary": record["validation_summary"],
                    "test_summary": record["test_summary"],
                    "folds": [
                        {
                            key: value
                            for key, value in fold.items()
                            if key not in ("predictions", "models")
                        }
                        | {
                            "models": {
                                name: {
                                    key: value
                                    for key, value in model.items()
                                    if key
                                    in (
                                        "schema_hash",
                                        "training_hash",
                                        "model_hash",
                                        "software_versions",
                                    )
                                }
                                for name, model in fold["models"].items()
                            }
                        }
                        for fold in record["folds"]
                    ],
                    "diagnostics": diagnostics,
                }
            )
            print(f"{scenario}: sealed {run.run_id}", flush=True)
        except Exception as exc:
            write_new(
                output / "failure.json",
                {
                    "scenario": scenario,
                    "error_type": type(exc).__name__,
                    "error": str(exc),
                    "completed_scenarios": [case["scenario"] for case in cases],
                    "test_exposure": "do not assume the failed case test remained untouched",
                },
            )
            raise
    summary = {
        "schema": "quantpilot.m8-experiments.v1",
        "disclaimer": DISCLAIMER,
        "protocol": json.loads((output / "protocol.json").read_text(encoding="utf-8")),
        "protocol_sha256": sha256((output / "protocol.json").read_bytes()).hexdigest(),
        "status": "complete",
        "cases": cases,
    }
    write_new(output / "summary.json", summary)
    print(f"Sealed {len(cases)} synthetic scenarios: {output}", flush=True)


if __name__ == "__main__":
    main()
