"""The fixed local decimal policy, independent of ambient context settings."""

from decimal import (
    ROUND_HALF_EVEN,
    Context,
    DivisionByZero,
    FloatOperation,
    InvalidOperation,
    Overflow,
    Underflow,
)

PRECISION_POLICY = "decimal34-half-even-v1"


def indicator_context() -> Context:
    """Create an independent, fully specified context with clean flags."""
    return Context(
        prec=34,
        rounding=ROUND_HALF_EVEN,
        Emin=-999999,
        Emax=999999,
        capitals=1,
        clamp=0,
        flags=[],
        traps=[InvalidOperation, DivisionByZero, Overflow, Underflow, FloatOperation],
    )
