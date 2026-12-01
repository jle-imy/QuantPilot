"""Shared mode selection for the workbench and its launcher."""

import os


def is_public_demo() -> bool:
    """Return True unless QUANTPILOT_PUBLIC_DEMO is unset or an explicit false token."""
    raw = os.environ.get("QUANTPILOT_PUBLIC_DEMO")
    return raw is not None and raw.strip().lower() not in {"0", "false", "no"}
