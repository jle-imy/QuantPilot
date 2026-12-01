"""Bounded AKShare adapter and strict conversion of its daily-bar records."""

import json
import math
import subprocess
import sys
import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Protocol

from quantpilot.data.contracts import (
    Adjustment,
    DailyBarsRequest,
    DailyBarsResult,
    Market,
    OHLCVBar,
)
from quantpilot.errors import (
    DataFetchError,
    DataValidationError,
    ProviderUnavailableError,
    QuantPilotError,
)

REQUIRED_COLUMNS = ("日期", "股票代码", "开盘", "收盘", "最高", "最低", "成交量", "成交额")
_SAFE_REMOTE_REASONS = frozenset(
    {
        "upstream access restriction",
        "temporary upstream HTTP failure",
        "upstream TLS or proxy failure",
        "upstream connection or timeout failure",
        "dependency unavailable or incompatible",
        "upstream data failed validation",
        "upstream response was not successful",
        "upstream data format is invalid",
        "upstream request failed",
    }
)


@dataclass(frozen=True, slots=True)
class RawDailyBars:
    """AKShare records accompanied by independently audited upstream identity."""

    columns: tuple[str, ...]
    records: tuple[Mapping[str, object], ...]
    source_code: str
    source_market: int


class AkshareClient(Protocol):
    def fetch(self, request: DailyBarsRequest, *, timeout: float) -> RawDailyBars:
        """Fetch one response within the supplied total deadline in seconds."""
        ...


class _RetryableFetchError(DataFetchError):
    """An explicitly identified transient transport failure."""


class _RemoteError(Exception):
    """Sanitized failure reported by an isolated worker."""


def _timeout_seconds(value: object) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value <= 0
    ):
        raise DataValidationError("timeout must be a finite positive number")
    return float(value)


def _validate_request(request: DailyBarsRequest) -> None:
    if not isinstance(request, DailyBarsRequest):
        raise DataValidationError("AKShare request must be a DailyBarsRequest")
    prefixes = {
        Market.SH: ("600", "601", "603", "605", "688"),
        Market.SZ: ("000", "001", "002", "003", "300", "301"),
    }
    if request.adjustment is not Adjustment.NONE:
        raise DataFetchError("AKShare adapter supports only unadjusted daily bars")
    if request.symbol.market not in prefixes or not request.symbol.code.startswith(
        prefixes[request.symbol.market]
    ):
        raise DataFetchError("AKShare adapter supports only the documented SH/SZ A-share scope")
    if (request.date_range.end - request.date_range.start).days + 1 > 366:
        raise DataFetchError("AKShare requests must span at most 366 calendar days")


def _number(value: object, field: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)):
        raise DataValidationError(f"{field} must be a finite number")
    try:
        number = Decimal(str(value))
    except InvalidOperation as exc:
        raise DataValidationError(f"{field} must be a finite number") from exc
    if not number.is_finite():
        raise DataValidationError(f"{field} must be a finite number")
    return number


def _trade_date(value: object) -> date:
    if type(value) is date:
        return value
    if isinstance(value, str):
        try:
            result = date.fromisoformat(value)
        except ValueError as exc:
            raise DataValidationError("日期 must be a date or YYYY-MM-DD") from exc
        if result.isoformat() == value:
            return result
    raise DataValidationError("日期 must be a date or YYYY-MM-DD without a time")


def _parse_daily_records(request: DailyBarsRequest, payload: RawDailyBars) -> tuple[OHLCVBar, ...]:
    """Validate and convert rows before clipping to the requested interval."""
    _validate_request(request)
    if not isinstance(payload, RawDailyBars):
        raise DataValidationError("AKShare payload must be RawDailyBars")
    expected_market = 1 if request.symbol.market is Market.SH else 0
    if (
        payload.source_code != request.symbol.code
        or type(payload.source_market) is not int
        or payload.source_market != expected_market
    ):
        raise DataValidationError("upstream code/market identity does not match request")
    if (
        not isinstance(payload.columns, tuple)
        or any(not isinstance(column, str) for column in payload.columns)
        or len(set(payload.columns)) != len(payload.columns)
        or not set(REQUIRED_COLUMNS).issubset(payload.columns)
    ):
        raise DataValidationError("AKShare columns are missing, duplicated, or invalid")
    if not isinstance(payload.records, tuple):
        raise DataValidationError("AKShare records must be a tuple")
    bars: list[OHLCVBar] = []
    previous: date | None = None
    for row in payload.records:
        if not isinstance(row, Mapping) or not set(REQUIRED_COLUMNS).issubset(row):
            raise DataValidationError("AKShare row is missing required fields")
        if row["股票代码"] != request.symbol.code:
            raise DataValidationError("row stock code does not match request")
        trade_date = _trade_date(row["日期"])
        if previous is not None and trade_date <= previous:
            raise DataValidationError("source dates must be unique and in ascending order")
        previous = trade_date
        source_volume = _number(row["成交量"], "成交量")
        parts = source_volume.as_tuple()
        assert isinstance(parts.exponent, int)
        volume = Decimal((parts.sign, parts.digits, parts.exponent + 2))
        if volume < 0 or volume != volume.to_integral_value():
            raise DataValidationError("成交量 must convert to nonnegative integer shares")
        bar = OHLCVBar(
            symbol=request.symbol,
            trade_date=trade_date,
            open=_number(row["开盘"], "开盘"),
            close=_number(row["收盘"], "收盘"),
            high=_number(row["最高"], "最高"),
            low=_number(row["最低"], "最低"),
            volume=int(volume),
            amount=_number(row["成交额"], "成交额"),
        )
        if request.date_range.start <= trade_date <= request.date_range.end:
            bars.append(bar)
    return tuple(bars)


def normalize_daily_records(request: DailyBarsRequest, payload: RawDailyBars) -> DailyBarsResult:
    """Normalize AKShare records without relabeling the response as synthetic.

    Decimal conversion preserves AKShare's parsed numeric precision; it cannot
    recover decimal text already rounded by its DataFrame conversion.
    """
    return DailyBarsResult(
        request, _parse_daily_records(request, payload), "akshare-eastmoney", is_synthetic=False
    )


class _SubprocessClient:
    def fetch(self, request: DailyBarsRequest, *, timeout: float) -> RawDailyBars:
        message = {
            "symbol": str(request.symbol),
            "start": request.date_range.start.isoformat(),
            "end": request.date_range.end.isoformat(),
            "timeout": timeout,
        }
        try:
            completed = subprocess.run(
                [sys.executable, "-I", "-m", "quantpilot.data.providers._akshare_worker"],
                input=json.dumps(message),
                text=True,
                encoding="utf-8",
                capture_output=True,
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise _RetryableFetchError("AKShare worker exceeded its total deadline") from exc
        except OSError as exc:
            raise ProviderUnavailableError("AKShare worker could not start") from exc
        if completed.returncode != 0:
            raise ProviderUnavailableError(
                "AKShare worker exited unsuccessfully"
            ) from _RemoteError("worker process failure")
        try:
            reply = json.loads(completed.stdout)
            if not isinstance(reply, dict):
                raise ValueError("response is not an object")
            if "error" in reply:
                kind = reply["error"]
                error_type: type[QuantPilotError] = {
                    "retryable": _RetryableFetchError,
                    "unavailable": ProviderUnavailableError,
                    "validation": DataValidationError,
                }.get(kind, DataFetchError)
                reason = reply.get("reason")
                safe_reason = (
                    reason
                    if isinstance(reason, str) and reason in _SAFE_REMOTE_REASONS
                    else "upstream failure"
                )
                raise error_type(f"AKShare: {safe_reason}") from _RemoteError(safe_reason)
            columns, records = reply["columns"], reply["records"]
            if not isinstance(columns, list) or not isinstance(records, list):
                raise ValueError("invalid records envelope")
            return RawDailyBars(tuple(columns), tuple(records), reply["code"], reply["market"])
        except (ValueError, KeyError, TypeError) as exc:
            if isinstance(exc, DataValidationError):
                raise
            raise DataFetchError("AKShare worker returned an invalid response") from exc


class AkshareDailyBarsProvider:
    """Fetch unadjusted SH/SZ daily bars using a bounded isolated worker."""

    def __init__(
        self,
        *,
        client: AkshareClient | None = None,
        timeout: float = 30.0,
        max_attempts: int = 1,
    ) -> None:
        deadline = _timeout_seconds(timeout)
        if type(max_attempts) is not int or not 1 <= max_attempts <= 3:
            raise DataValidationError("max_attempts must be an integer from 1 through 3")
        self._client = client if client is not None else _SubprocessClient()
        self._timeout = deadline
        self._max_attempts = max_attempts

    def fetch_daily(self, request: DailyBarsRequest) -> DailyBarsResult:
        _validate_request(request)
        for attempt in range(self._max_attempts):
            try:
                payload = self._client.fetch(request, timeout=self._timeout)
                return normalize_daily_records(request, payload)
            except (_RetryableFetchError, TimeoutError, ConnectionError) as exc:
                if attempt + 1 == self._max_attempts:
                    raise DataFetchError(
                        "AKShare connection/timeout or temporary HTTP failure "
                        "exhausted allowed attempts"
                    ) from exc
                time.sleep(min(0.25 * 2**attempt, 1.0))
        raise AssertionError("validated attempt count must execute at least once")
