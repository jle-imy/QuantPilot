"""Print a deterministic JSON screening report for the built-in synthetic watchlist."""

import argparse
import json
import sys
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from quantpilot.errors import QuantPilotError
from quantpilot.screener.service import screen_pool
from quantpilot.screener.synthetic import DEMO_CUTOFF, DEMO_SCREEN_DATE, make_demo_pool


def _decimal_argument(value: str) -> Decimal:
    try:
        return Decimal(value)
    except InvalidOperation as exc:
        raise argparse.ArgumentTypeError("expected a decimal amount in CNY") from exc


def main(argv: list[str] | None = None) -> int:
    """Read only CLI arguments and the fixture, and write one report to stdout."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--date",
        type=date.fromisoformat,
        default=DEMO_SCREEN_DATE,
        help="screening date (default: %(default)s)",
    )
    parser.add_argument(
        "--cutoff",
        type=datetime.fromisoformat,
        help="ISO timestamp with UTC offset (default: 16:00 +08:00 on --date)",
    )
    parser.add_argument(
        "--min-median-amount-cny",
        type=_decimal_argument,
        default=Decimal("1000"),
        help="inclusive median turnover threshold, in CNY (default: %(default)s)",
    )
    args = parser.parse_args(argv)
    cutoff = args.cutoff or datetime.combine(args.date, DEMO_CUTOFF.timetz())
    try:
        report = screen_pool(make_demo_pool(), args.date, cutoff, args.min_median_amount_cny)
    except QuantPilotError as exc:
        print(f"Screening error: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report.to_dict(), indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
