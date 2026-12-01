"""One-shot AKShare bridge; imported third-party code stays in this process."""

import contextlib
import importlib
import json
import sys
from datetime import date
from typing import Any

from quantpilot.data.contracts import DailyBarsRequest, DateRange, StockSymbol
from quantpilot.data.providers.akshare import REQUIRED_COLUMNS, _timeout_seconds, _validate_request
from quantpilot.errors import DataFetchError, DataValidationError, ProviderUnavailableError


class _WorkerFailure(Exception):
    def __init__(self, kind: str, reason: str) -> None:
        super().__init__(reason)
        self.kind = kind
        self.reason = reason


def _fetch(request: DailyBarsRequest, timeout: float) -> dict[str, object]:
    """Bridge untyped AKShare objects and audit its actual HTTP response."""
    _validate_request(request)
    timeout = _timeout_seconds(timeout)
    try:
        ak: Any = importlib.import_module("akshare")
        http: Any = importlib.import_module("akshare.utils.http")
        requests: Any = importlib.import_module("requests")
    except ImportError as exc:
        raise ProviderUnavailableError("AKShare dependency is unavailable") from exc
    if ak.__version__ != "1.20.37":
        raise ProviderUnavailableError("AKShare version must be 1.20.37")
    ak.set_timeout((min(5.0, timeout / 3), min(10.0, timeout / 3)))
    original_get = http.get
    metadata: dict[str, object] = {}
    call_count = 0

    def audited_get(*args: Any, **kwargs: Any) -> Any:
        nonlocal call_count
        call_count += 1
        if call_count != 1:
            raise DataFetchError("unexpected additional HTTP request")
        response = original_get(*args, **kwargs)
        if response.status_code in (403, 429):
            raise _WorkerFailure("fetch", "upstream access restriction")
        if response.status_code in (500, 502, 503, 504):
            raise _WorkerFailure("retryable", "temporary upstream HTTP failure")
        response.raise_for_status()
        body = response.json()
        if not isinstance(body, dict) or type(body.get("rc")) is not int or body["rc"] != 0:
            raise DataFetchError("upstream response did not confirm success")
        data = body.get("data")
        if not isinstance(data, dict):
            raise DataFetchError("upstream response did not confirm a data record")
        expected_market = 1 if request.symbol.market.value == "SH" else 0
        if (
            data.get("code") != request.symbol.code
            or type(data.get("market")) is not int
            or data["market"] != expected_market
        ):
            raise DataValidationError("upstream response identity mismatch")
        klines = data.get("klines")
        if not isinstance(klines, list) or any(not isinstance(line, str) for line in klines):
            raise DataValidationError("upstream klines must be a list of strings")
        metadata.update(code=data["code"], market=data["market"], count=len(klines))
        return response

    http.get = audited_get
    try:
        frame = ak.stock_zh_a_hist(
            symbol=request.symbol.code,
            period="daily",
            start_date=request.date_range.start.strftime("%Y%m%d"),
            end_date=request.date_range.end.strftime("%Y%m%d"),
            adjust="",
        )
    except http.Push2RateLimitError as exc:
        raise _WorkerFailure("fetch", "upstream access restriction") from exc
    except (requests.exceptions.SSLError, requests.exceptions.ProxyError) as exc:
        raise _WorkerFailure("fetch", "upstream TLS or proxy failure") from exc
    except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as exc:
        raise _WorkerFailure("retryable", "upstream connection or timeout failure") from exc
    finally:
        http.get = original_get
    if call_count != 1 or not metadata:
        raise DataFetchError("AKShare did not produce an audited response")
    if len(frame) != metadata["count"]:
        raise DataValidationError("AKShare row count differs from audited source")
    if metadata["count"] == 0:
        columns: list[str] = list(REQUIRED_COLUMNS)
        records: list[dict[str, object]] = []
    else:
        columns = list(frame.columns)
        records = frame.to_dict(orient="records")
        # Date and scalar objects must be JSON-safe while preserving parsed values.
        for record in records:
            for key, value in record.items():
                if type(value) is date:
                    record[key] = value.isoformat()
                elif hasattr(value, "item"):
                    record[key] = value.item()
    return {
        "columns": columns,
        "records": records,
        "code": metadata["code"],
        "market": metadata["market"],
    }


def main() -> None:
    """Read one request and emit a sanitized JSON success or failure envelope."""
    try:
        message = json.load(sys.stdin)
        if not isinstance(message, dict):
            raise DataValidationError("worker request must be an object")
        request = DailyBarsRequest(
            StockSymbol.parse(message["symbol"]),
            DateRange(date.fromisoformat(message["start"]), date.fromisoformat(message["end"])),
        )
        _validate_request(request)
        # Third-party output must never contaminate the worker's JSON protocol.
        with contextlib.redirect_stdout(sys.stderr):
            reply = _fetch(request, _timeout_seconds(message["timeout"]))
        output = json.dumps(reply, ensure_ascii=True, allow_nan=False)
    except _WorkerFailure as exc:
        output = json.dumps({"error": exc.kind, "reason": exc.reason})
    except ProviderUnavailableError:
        output = json.dumps(
            {"error": "unavailable", "reason": "dependency unavailable or incompatible"}
        )
    except DataValidationError:
        output = json.dumps({"error": "validation", "reason": "upstream data failed validation"})
    except DataFetchError:
        output = json.dumps({"error": "fetch", "reason": "upstream response was not successful"})
    except (ValueError, TypeError, KeyError, AttributeError):
        output = json.dumps({"error": "validation", "reason": "upstream data format is invalid"})
    except Exception:
        # The process boundary intentionally exposes no upstream text or traceback.
        output = json.dumps({"error": "fetch", "reason": "upstream request failed"})
    sys.stdout.write(output)


if __name__ == "__main__":
    main()
