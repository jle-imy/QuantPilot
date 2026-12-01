"""Local diagnostics and explicitly requested market-data retrieval."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from datetime import date

from quantpilot import __version__
from quantpilot.config import load_config
from quantpilot.data.contracts import Adjustment, DailyBarsRequest, DateRange, StockSymbol
from quantpilot.data.serialization import daily_result_as_dict
from quantpilot.environment import inspect_environment
from quantpilot.errors import (
    CacheConflictError,
    CacheError,
    CachePolicyError,
    DataFetchError,
    IndicatorCalculationError,
    QuantPilotError,
)
from quantpilot.logging import configure_logging


def _date_argument(value: str) -> date:
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("expected YYYY-MM-DD") from exc
    if parsed.isoformat() != value:
        raise argparse.ArgumentTypeError("expected YYYY-MM-DD")
    return parsed


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="QuantPilot local A-share research toolkit")
    parser.add_argument("--version", action="version", version=f"QuantPilot {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("version", help="Show package version")
    doctor = commands.add_parser("doctor", help="Check the local runtime (offline, read-only)")
    doctor.add_argument("--json", action="store_true", help="Emit machine-readable JSON")
    for name, help_text in (
        ("config", "Show resolved configuration without creating directories"),
        ("check", "Validate configuration and initialize configured logging"),
    ):
        command = commands.add_parser(name, help=help_text)
        command.add_argument("--config", metavar="PATH", help="Path to a UTF-8 TOML file")
    daily = commands.add_parser("fetch-daily", help="Request real daily bars (uses the network)")
    daily.add_argument("--symbol", required=True, metavar="CODE.MARKET")
    daily.add_argument("--start", required=True, type=_date_argument, metavar="YYYY-MM-DD")
    daily.add_argument("--end", required=True, type=_date_argument, metavar="YYYY-MM-DD")
    daily.add_argument("--adjustment", choices=[item.value for item in Adjustment], default="none")
    daily.add_argument("--timeout", type=float, default=30.0, help="Total seconds per attempt")
    daily.add_argument(
        "--attempts", type=int, default=1, help="1 to 3; only transient failures retry"
    )
    from quantpilot.cache_cli import age_argument

    for name in ("cache-daily", "cache-status"):
        cache = commands.add_parser(name, help="Use/inspect exact-request local daily cache")
        cache.add_argument("--symbol", required=True, metavar="CODE.MARKET")
        cache.add_argument("--start", required=True, type=_date_argument)
        cache.add_argument("--end", required=True, type=_date_argument)
        cache.add_argument("--provider", choices=["akshare", "synthetic"], default="akshare")
        cache.add_argument("--config", metavar="PATH")
        cache.add_argument(
            "--cache-dir", metavar="PATH", help="Override configured cache directory"
        )
        cache.add_argument("--max-age-seconds", type=age_argument, default=age_argument("86400"))
        if name == "cache-daily":
            cache.add_argument(
                "--mode", choices=["cache-only", "prefer-cache", "refresh"], default="cache-only"
            )
            cache.add_argument(
                "--allow-provider",
                "--allow-network",
                action="store_true",
                help="Permit provider access; real persistence requires applicable data rights",
            )
            cache.add_argument("--allow-stale", action="store_true")
            cache.add_argument("--stale-if-error", action="store_true")
            cache.add_argument("--allow-empty-refresh", action="store_true")
    indicators = commands.add_parser("indicators", help="Calculate indicators offline (read-only)")
    indicators.add_argument("--symbol", required=True, metavar="CODE.MARKET")
    indicators.add_argument("--start", required=True, type=_date_argument)
    indicators.add_argument("--end", required=True, type=_date_argument)
    indicators.add_argument("--source", choices=["synthetic", "cache"], default="synthetic")
    indicators.add_argument(
        "--indicator", choices=["all", "ma", "ema", "macd", "rsi"], default="all"
    )
    indicators.add_argument(
        "--price-field", choices=["open", "high", "low", "close"], default="close"
    )
    for parameter in ("window", "span", "fast", "slow", "signal", "period"):
        indicators.add_argument(f"--{parameter}", type=int)
    indicators.add_argument("--seed", choices=["first", "sma"])
    indicators.add_argument("--cache-provider", choices=["akshare", "synthetic"])
    indicators.add_argument("--config", metavar="PATH")
    indicators.add_argument("--cache-dir", metavar="PATH")
    indicators.add_argument("--max-age-seconds", type=age_argument)
    indicators.add_argument("--allow-stale", action="store_true")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Return 0 success; 1 doctor, 2 input, 3 fetch, 4 policy, 5 storage, 6 conflict, 7 math."""
    args = _parser().parse_args(argv)
    try:
        if args.command == "version":
            print(__version__)
        elif args.command == "doctor":
            report = inspect_environment()
            if args.json:
                print(json.dumps(report.as_dict(), ensure_ascii=True, indent=2))
            else:
                for key, value in report.as_dict().items():
                    print(f"{key}: {value}")
            return 0 if report.ok else 1
        elif args.command == "fetch-daily":
            from quantpilot.data.providers.akshare import AkshareDailyBarsProvider

            request = DailyBarsRequest(
                StockSymbol.parse(args.symbol),
                DateRange(args.start, args.end),
                Adjustment(args.adjustment),
            )
            result = AkshareDailyBarsProvider(
                timeout=args.timeout, max_attempts=args.attempts
            ).fetch_daily(request)
            print(json.dumps(daily_result_as_dict(result), ensure_ascii=True, indent=2))
        elif args.command in ("cache-daily", "cache-status"):
            from quantpilot.cache_cli import run_cache_command

            request = DailyBarsRequest(
                StockSymbol.parse(args.symbol), DateRange(args.start, args.end)
            )
            return run_cache_command(args, request)
        elif args.command == "indicators":
            from quantpilot.indicator_cli import run_indicator_command

            request = DailyBarsRequest(
                StockSymbol.parse(args.symbol), DateRange(args.start, args.end)
            )
            return run_indicator_command(args, request)
        else:
            config = load_config(args.config)
            if args.command == "config":
                print(json.dumps(config.as_dict(), ensure_ascii=True, indent=2))
            else:
                log_file = config.log_dir / "quantpilot.log" if config.log_to_file else None
                logger = configure_logging(config.log_level, log_file)
                logger.info("Configuration validated; M0 infrastructure ready")
                print("QuantPilot M0 ready (offline infrastructure only).")
        return 0
    except IndicatorCalculationError as exc:
        print(f"quantpilot: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 7
    except CachePolicyError as exc:
        print(f"quantpilot: {exc}", file=sys.stderr)
        return 4
    except CacheConflictError as exc:
        print(f"quantpilot: {exc}", file=sys.stderr)
        return 6
    except CacheError as exc:
        print(f"quantpilot: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 5
    except DataFetchError as exc:
        print(f"quantpilot: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 3
    except QuantPilotError as exc:
        print(f"quantpilot: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
