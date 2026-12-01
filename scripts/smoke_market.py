"""Explicitly authorized, bounded real-market smoke; never persist raw market bars."""

import argparse
import hashlib
import json
import time
from contextlib import ExitStack
from datetime import UTC, date, datetime
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from quantpilot import __version__
from quantpilot.data import Adjustment, DailyBarsRequest, DailyBarsResult, DateRange, StockSymbol
from quantpilot.data.providers.akshare import (
    AkshareDailyBarsProvider,
    RawDailyBars,
    normalize_daily_records,
)
from quantpilot.errors import DataFetchError, DataValidationError, ProviderUnavailableError
from quantpilot.paths import validate_path

_SYMBOLS = ("600000.SH", "000001.SZ", "300750.SZ", "688981.SH", "600000.SH")
_WINDOW = DateRange(date(2024, 1, 2), date(2024, 1, 5))
_SOURCE = "akshare-eastmoney"
_UNITS = {"prices": "CNY/share", "volume": "shares", "amount": "CNY"}


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def _akshare_version() -> str | None:
    try:
        return version("akshare")
    except PackageNotFoundError:
        return None


def _digest(result: DailyBarsResult) -> str:
    rows = [
        {
            "symbol": str(bar.symbol),
            "date": bar.trade_date.isoformat(),
            "open": str(bar.open),
            "high": str(bar.high),
            "low": str(bar.low),
            "close": str(bar.close),
            "volume": bar.volume,
            "amount": None if bar.amount is None else str(bar.amount),
        }
        for bar in result.bars
    ]
    encoded = json.dumps(rows, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _offline_checks() -> list[dict[str, str]]:
    checks = []
    for name, request in (
        ("BJ_rejected", DailyBarsRequest(StockSymbol.parse("920000.BJ"), _WINDOW)),
        (
            "QFQ_rejected",
            DailyBarsRequest(StockSymbol.parse("600000.SH"), _WINDOW, Adjustment.QFQ),
        ),
    ):
        # No provider or client exists in this preflight: it cannot issue an HTTP request.
        try:
            normalize_daily_records(request, RawDailyBars((), (), "", -1))
        except DataFetchError:
            checks.append({"name": name, "status": "passed"})
        except Exception:
            checks.append({"name": name, "status": "failed"})
        else:
            checks.append({"name": name, "status": "failed"})
    return checks


def _safe_error(exc: Exception) -> str:
    if isinstance(exc, ProviderUnavailableError):
        return "provider_unavailable"
    if isinstance(exc, DataValidationError):
        return "data_validation_failed"
    if isinstance(exc, DataFetchError):
        return "data_fetch_failed"
    if isinstance(exc, (TimeoutError, ConnectionError)):
        return "transport_failed"
    return "unexpected_failure"


def _safe_reason(exc: Exception) -> str:
    reasons = {
        "upstream access restriction": "upstream_access_restriction",
        "upstream TLS or proxy failure": "tls_or_proxy_failure",
        "temporary upstream HTTP failure": "temporary_upstream_http_failure",
        "upstream connection or timeout failure": "connection_or_timeout_failure",
        "dependency unavailable or incompatible": "dependency_unavailable_or_incompatible",
        "AKShare worker exceeded its total deadline": "total_deadline_exceeded",
        "AKShare connection/timeout or temporary HTTP failure exhausted allowed attempts": (
            "attempts_exhausted"
        ),
    }
    reasons.update({f"AKShare: {message}": reason for message, reason in list(reasons.items())})
    current: BaseException | None = exc
    fallback = "unclassified_failure"
    for _ in range(5):
        if current is None:
            break
        message = current.args[0] if len(current.args) == 1 else None
        reason = reasons.get(message) if isinstance(message, str) else None
        if reason == "attempts_exhausted":
            fallback = reason
        elif reason is not None:
            return reason
        current = current.__cause__
    return fallback


def _run() -> dict[str, object]:
    requests = [DailyBarsRequest(StockSymbol.parse(symbol), _WINDOW) for symbol in _SYMBOLS]
    entries: list[dict[str, object]] = [
        {
            "request": {
                "symbol": str(request.symbol),
                "start": request.date_range.start.isoformat(),
                "end": request.date_range.end.isoformat(),
                "adjustment": request.adjustment.value,
            },
            "status": "not_run",
            "started_at_utc": None,
            "finished_at_utc": None,
            "rowcount": None,
            "datefirst": None,
            "datelast": None,
            "units": dict(_UNITS),
            "normalized_sha256": None,
            "is_synthetic": None,
        }
        for request in requests
    ]
    checks = _offline_checks()
    report: dict[str, object] = {
        "status": "failed",
        "started_at_utc": _utc_now(),
        "finished_at_utc": None,
        "version": {"quantpilot": __version__, "akshare": _akshare_version()},
        "source": _SOURCE,
        "checks": checks,
        "requests": entries,
    }
    if any(check["status"] != "passed" for check in checks):
        report["error"] = "offline_preflight_failed"
        report["finished_at_utc"] = _utc_now()
        return report
    try:
        provider = AkshareDailyBarsProvider(timeout=30.0, max_attempts=1)
    except Exception as exc:
        report["error"] = _safe_error(exc)
        report["safe_reason"] = _safe_reason(exc)
        report["finished_at_utc"] = _utc_now()
        return report
    first_hash: str | None = None
    first_structure: tuple[date, ...] | None = None
    for index, (request, entry) in enumerate(zip(requests, entries, strict=True)):
        try:
            if index:
                time.sleep(2.0)
            entry["started_at_utc"] = _utc_now()
            result = provider.fetch_daily(request)
            if (
                not isinstance(result, DailyBarsResult)
                or result.request != request
                or result.provider != _SOURCE
                or result.is_synthetic
                or not result.bars
            ):
                raise DataValidationError("smoke requires nonempty, matching real-source results")
            # Revalidate the result boundary before claiming a smoke success.
            DailyBarsResult(
                result.request,
                result.bars,
                result.provider,
                result.is_synthetic,
                result.adjustment_as_of,
            )
            digest = _digest(result)
            structure = tuple(bar.trade_date for bar in result.bars)
            entry.update(
                rowcount=len(result.bars),
                datefirst=result.bars[0].trade_date.isoformat(),
                datelast=result.bars[-1].trade_date.isoformat(),
                normalized_sha256=digest,
                is_synthetic=result.is_synthetic,
            )
            if index == 0:
                first_hash, first_structure = digest, structure
            elif index == len(requests) - 1 and (
                digest != first_hash or structure != first_structure
            ):
                entry.update(status="failed", error="repeat_result_changed")
                break
            entry["status"] = "passed"
        except Exception as exc:
            entry.update(status="failed", error=_safe_error(exc), safe_reason=_safe_reason(exc))
            break
        finally:
            entry["finished_at_utc"] = _utc_now()
    else:
        report["status"] = "passed"
    report["finished_at_utc"] = _utc_now()
    return report


def main(argv: list[str] | None = None) -> int:
    """Run only with explicit network authorization and emit a summary JSON report."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--allow-network", action="store_true", help="Authorize up to five requests"
    )
    parser.add_argument(
        "--output", type=Path, help="New summary file; relative paths use the invocation directory"
    )
    args = parser.parse_args(argv)
    if not args.allow_network:
        parser.error("real-market smoke requires explicit --allow-network")
    with ExitStack() as stack:
        output = None
        if args.output is not None:
            try:
                validate_path(args.output)
                if not args.output.parent.is_dir():
                    parser.error("output parent must be an existing directory")
                # Reserve before any network activity; exclusive creation never overwrites a file.
                output = stack.enter_context(args.output.open("x", encoding="utf-8"))
            except (ValueError, OSError):
                parser.error("output must be a valid new file in an existing directory")
        report = _run()
        if output is not None:
            try:
                output.write(json.dumps(report, ensure_ascii=True, indent=2) + "\n")
                output.flush()
            except OSError:
                report.update(status="failed", error="report_write_failed")
            finally:
                try:
                    stack.close()
                except OSError:
                    report.update(status="failed", error="report_write_failed")
    print(json.dumps(report, ensure_ascii=True, indent=2))
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
