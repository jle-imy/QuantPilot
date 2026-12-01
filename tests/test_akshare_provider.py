"""Offline adapter, process-boundary, and actual worker-bridge tests."""

import io
import json
import subprocess
import sys
from dataclasses import replace
from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from quantpilot.data import DailyBarsRequest, DateRange, StockSymbol
from quantpilot.data.providers import _akshare_worker as worker
from quantpilot.data.providers import akshare as adapter
from quantpilot.errors import DataFetchError, DataValidationError, ProviderUnavailableError

REQUEST = DailyBarsRequest(
    StockSymbol.parse("600000.SH"), DateRange(date(2024, 1, 2), date(2024, 1, 5))
)
EMPTY = adapter.RawDailyBars(adapter.REQUIRED_COLUMNS, (), "600000", 1)


@pytest.mark.parametrize("timeout", [True, False, 0, -1, float("nan"), float("inf"), "30"])
def test_invalid_deadline(timeout: object) -> None:
    with pytest.raises(DataValidationError):
        adapter.AkshareDailyBarsProvider(timeout=timeout)


@pytest.mark.parametrize("attempts", [True, 0, -1, 4, 1.5, "2"])
def test_invalid_attempt_limit(attempts: object) -> None:
    with pytest.raises(DataValidationError):
        adapter.AkshareDailyBarsProvider(max_attempts=attempts)


def test_injected_client_preserves_request_and_deadline() -> None:
    client = SimpleNamespace(fetch=Mock(return_value=EMPTY))
    result = adapter.AkshareDailyBarsProvider(client=client, timeout=7).fetch_daily(REQUEST)
    assert result.bars == () and not result.is_synthetic
    assert result.provider == "akshare-eastmoney"
    client.fetch.assert_called_once_with(REQUEST, timeout=7.0)


def test_transient_retry_is_bounded_and_backed_off(monkeypatch: pytest.MonkeyPatch) -> None:
    sleep = Mock()
    monkeypatch.setattr(adapter.time, "sleep", sleep)
    client = SimpleNamespace(fetch=Mock(side_effect=[TimeoutError(), ConnectionError(), EMPTY]))
    assert adapter.AkshareDailyBarsProvider(client=client, max_attempts=3).fetch_daily(REQUEST)
    assert client.fetch.call_count == 3
    assert [call.args[0] for call in sleep.call_args_list] == [0.25, 0.5]


def test_default_single_attempt_preserves_timeout_cause() -> None:
    error = TimeoutError("offline timeout")
    client = SimpleNamespace(fetch=Mock(side_effect=error))
    with pytest.raises(DataFetchError) as caught:
        adapter.AkshareDailyBarsProvider(client=client).fetch_daily(REQUEST)
    assert caught.value.__cause__ is error
    assert client.fetch.call_count == 1


@pytest.mark.parametrize("error", [DataFetchError("restricted"), DataValidationError("schema")])
def test_nontransient_failure_never_retried(error: Exception) -> None:
    client = SimpleNamespace(fetch=Mock(side_effect=error))
    with pytest.raises(type(error)):
        adapter.AkshareDailyBarsProvider(client=client, max_attempts=3).fetch_daily(REQUEST)
    assert client.fetch.call_count == 1


def test_subprocess_deadline_and_isolation(monkeypatch: pytest.MonkeyPatch) -> None:
    run = Mock(
        return_value=subprocess.CompletedProcess(
            [],
            0,
            json.dumps(
                {"columns": list(EMPTY.columns), "records": [], "code": "600000", "market": 1}
            ),
        )
    )
    monkeypatch.setattr(adapter.subprocess, "run", run)
    assert adapter.AkshareDailyBarsProvider(timeout=8).fetch_daily(REQUEST).bars == ()
    args, kwargs = run.call_args
    assert args[0][1:] == ["-I", "-m", "quantpilot.data.providers._akshare_worker"]
    assert kwargs["timeout"] == 8
    assert json.loads(kwargs["input"])["symbol"] == "600000.SH"
    assert "env" not in kwargs  # Preserve existing proxy/authentication environment.


@pytest.mark.parametrize(
    ("kind", "expected"),
    [
        ("fetch", DataFetchError),
        ("validation", DataValidationError),
        ("unavailable", ProviderUnavailableError),
    ],
)
def test_remote_errors_preserve_sanitized_cause(
    monkeypatch: pytest.MonkeyPatch, kind: str, expected: type[Exception]
) -> None:
    monkeypatch.setattr(
        adapter.subprocess,
        "run",
        Mock(
            return_value=subprocess.CompletedProcess(
                [], 0, json.dumps({"error": kind, "reason": "upstream access restriction"})
            )
        ),
    )
    with pytest.raises(expected) as caught:
        adapter.AkshareDailyBarsProvider().fetch_daily(REQUEST)
    assert "upstream access restriction" in str(caught.value)
    assert str(caught.value.__cause__) == "upstream access restriction"


@pytest.mark.parametrize("output", ["not json", "[]", "{}", '{"columns":null,"records":[]}'])
def test_worker_protocol_corruption_is_failure(
    monkeypatch: pytest.MonkeyPatch, output: str
) -> None:
    monkeypatch.setattr(
        adapter.subprocess, "run", Mock(return_value=subprocess.CompletedProcess([], 0, output))
    )
    with pytest.raises(DataFetchError):
        adapter.AkshareDailyBarsProvider().fetch_daily(REQUEST)


def _bridge(
    monkeypatch: pytest.MonkeyPatch, body: object, status: int = 200
) -> tuple[object, Mock]:
    """Use real worker audit logic with only the third-party/network boundary replaced."""

    class Push2RateLimitError(ConnectionError):
        pass

    response = SimpleNamespace(status_code=status, json=lambda: body, raise_for_status=Mock())
    original_get = Mock(return_value=response)
    http = SimpleNamespace(get=original_get, Push2RateLimitError=Push2RateLimitError)

    def fetch(**kwargs: object) -> object:
        http.get("https://push2his.eastmoney.com/api/qt/stock/kline/get", params=kwargs)
        return SimpleNamespace(__len__=lambda: 0)

    class Frame:
        def __len__(self) -> int:
            return 0

    def stock_fetch(**kwargs: object) -> Frame:
        fetch(**kwargs)
        return Frame()

    ak = SimpleNamespace(
        __version__="1.20.37", set_timeout=Mock(), stock_zh_a_hist=Mock(side_effect=stock_fetch)
    )
    exceptions = SimpleNamespace(
        SSLError=type("SSLError", (Exception,), {}),
        ProxyError=type("ProxyError", (Exception,), {}),
        Timeout=TimeoutError,
        ConnectionError=ConnectionError,
    )
    modules = {
        "akshare": ak,
        "akshare.utils.http": http,
        "requests": SimpleNamespace(exceptions=exceptions),
    }
    monkeypatch.setattr(worker.importlib, "import_module", modules.__getitem__)
    return http, original_get


def test_worker_confirms_identity_before_accepting_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    http, original = _bridge(
        monkeypatch, {"rc": 0, "data": {"code": "600000", "market": 1, "klines": []}}
    )
    result = worker._fetch(REQUEST, 30)
    assert result["records"] == [] and result["columns"] == list(adapter.REQUIRED_COLUMNS)
    assert http.get is original


@pytest.mark.parametrize(
    "body",
    [
        {"rc": 0, "data": None},
        {"rc": 1, "data": {"code": "600000", "market": 1, "klines": []}},
        {"rc": 0, "data": {"code": "000001", "market": 1, "klines": []}},
        {"rc": 0, "data": {"code": "600000", "market": True, "klines": []}},
        {"rc": 0, "data": {"code": "600000", "market": 1, "klines": None}},
    ],
)
def test_worker_rejects_ambiguous_empty_and_bad_identity(
    monkeypatch: pytest.MonkeyPatch, body: object
) -> None:
    http, original = _bridge(monkeypatch, body)
    with pytest.raises((DataFetchError, DataValidationError)):
        worker._fetch(REQUEST, 30)
    assert http.get is original


@pytest.mark.parametrize(("status", "kind"), [(403, "fetch"), (429, "fetch"), (503, "retryable")])
def test_worker_distinguishes_access_restriction_from_transient_status(
    monkeypatch: pytest.MonkeyPatch, status: int, kind: str
) -> None:
    http, original = _bridge(monkeypatch, {}, status)
    with pytest.raises(worker._WorkerFailure) as caught:
        worker._fetch(REQUEST, 30)
    assert caught.value.kind == kind
    assert http.get is original


def test_real_isolated_worker_rejects_unsupported_request_before_third_party_import() -> None:
    completed = subprocess.run(
        [sys.executable, "-I", "-m", "quantpilot.data.providers._akshare_worker"],
        input=json.dumps(
            {"symbol": "600000.BJ", "start": "2024-01-02", "end": "2024-01-05", "timeout": 1}
        ),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=5,
        check=False,
    )
    assert completed.returncode == 0
    assert json.loads(completed.stdout)["error"] == "fetch"
    assert completed.stderr == ""


@pytest.mark.parametrize("timeout", [True, None, "30", 0, -1, float("nan"), float("inf")])
def test_worker_protocol_rejects_invalid_timeout_before_import(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], timeout: object
) -> None:
    importer = Mock(side_effect=AssertionError("invalid input must not import third-party code"))
    monkeypatch.setattr(worker.importlib, "import_module", importer)
    monkeypatch.setattr(
        worker.sys,
        "stdin",
        io.StringIO(
            json.dumps(
                {
                    "symbol": "600000.SH",
                    "start": "2024-01-02",
                    "end": "2024-01-05",
                    "timeout": timeout,
                }
            )
        ),
    )
    worker.main()
    assert json.loads(capsys.readouterr().out)["error"] == "validation"
    importer.assert_not_called()


@pytest.mark.parametrize("message", ["[]", "null", "{}", "invalid JSON"])
def test_worker_protocol_rejects_invalid_envelope(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], message: str
) -> None:
    monkeypatch.setattr(worker.sys, "stdin", io.StringIO(message))
    worker.main()
    assert json.loads(capsys.readouterr().out)["error"] == "validation"


def test_worker_error_protocol_does_not_echo_untrusted_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret = "https://user:password@private-proxy.invalid"
    monkeypatch.setattr(
        adapter.subprocess,
        "run",
        Mock(
            return_value=subprocess.CompletedProcess(
                [], 0, json.dumps({"error": "fetch", "reason": secret})
            )
        ),
    )
    with pytest.raises(DataFetchError) as caught:
        adapter.AkshareDailyBarsProvider().fetch_daily(REQUEST)
    assert secret not in str(caught.value)
    assert secret not in str(caught.value.__cause__)


@pytest.mark.parametrize("wrong_identity", [False, True])
def test_real_akshare_nonempty_synthetic_http_response(
    monkeypatch: pytest.MonkeyPatch, wrong_identity: bool
) -> None:
    """Real AKShare/Pandas parser; the sole HTTP response is explicitly synthetic."""
    ak = pytest.importorskip("akshare")
    pytest.importorskip("pandas")
    import akshare.utils.http as http
    import requests

    response = requests.Response()
    response.status_code = 200
    response._content = json.dumps(
        {
            "rc": 0,
            "data": {
                "code": "000001" if wrong_identity else "600000",
                "market": 1,
                "klines": [
                    "2024-01-02,10.10,10.20,10.30,10.00,12.34,12500.25,3,1,0.1,0.5",
                    "2024-01-05,10.20,10.20,10.20,10.20,0,0,0,0,0,0",
                ],
            },
        }
    ).encode()
    get = Mock(return_value=response)
    monkeypatch.setattr(http, "get", get)
    previous_timeout = ak.get_timeout()
    try:
        if wrong_identity:
            with pytest.raises(DataValidationError):
                worker._fetch(REQUEST, 30)
        else:
            payload = worker._fetch(REQUEST, 30)
            raw = adapter.RawDailyBars(
                tuple(payload["columns"]),
                tuple(payload["records"]),
                payload["code"],
                payload["market"],
            )
            result = adapter.normalize_daily_records(REQUEST, raw)
            assert [bar.volume for bar in result.bars] == [1234, 0]
            assert str(result.bars[0].open) == "10.1"
            assert str(result.bars[0].amount) == "12500.25"
            assert [bar.trade_date for bar in result.bars] == [date(2024, 1, 2), date(2024, 1, 5)]
        get.assert_called_once()
        assert http.get is get  # Audit wrapper restored, including after an identity failure.
    finally:
        ak.set_timeout(previous_timeout)


@pytest.mark.parametrize(
    "symbol",
    ["600000.SZ", "000001.SH", "430047.BJ", "510300.SH", "159001.SZ", "689009.SH"],
)
def test_unsupported_security_scope_fails_before_client_call(symbol: str) -> None:
    client = SimpleNamespace(fetch=Mock(side_effect=AssertionError("client must not be called")))
    request = replace(REQUEST, symbol=StockSymbol.parse(symbol))
    with pytest.raises(DataFetchError, match="documented SH/SZ A-share scope"):
        adapter.AkshareDailyBarsProvider(client=client).fetch_daily(request)
    client.fetch.assert_not_called()


@pytest.mark.parametrize("days", [366, 367])
def test_calendar_day_limit_is_inclusive_and_checked_before_fetch(days: int) -> None:
    request = replace(
        REQUEST,
        date_range=DateRange(date(2024, 1, 1), date(2024, 1, 1) + timedelta(days=days - 1)),
    )
    client = SimpleNamespace(fetch=Mock(return_value=EMPTY))
    provider = adapter.AkshareDailyBarsProvider(client=client)
    if days == 366:
        assert provider.fetch_daily(request).bars == ()
        client.fetch.assert_called_once_with(request, timeout=30.0)
    else:
        with pytest.raises(DataFetchError, match="366"):
            provider.fetch_daily(request)
        client.fetch.assert_not_called()


@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        (subprocess.TimeoutExpired("synthetic-worker", 1), adapter._RetryableFetchError),
        (OSError("synthetic launch failure"), ProviderUnavailableError),
    ],
)
def test_subprocess_transport_failure_preserves_original_cause(
    monkeypatch: pytest.MonkeyPatch, failure: Exception, expected: type[Exception]
) -> None:
    monkeypatch.setattr(adapter.subprocess, "run", Mock(side_effect=failure))
    with pytest.raises(expected) as caught:
        adapter._SubprocessClient().fetch(REQUEST, timeout=1)
    assert caught.value.__cause__ is failure


def test_unsuccessful_worker_exit_is_unavailable_without_echoing_stderr(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    private_stderr = "synthetic private proxy credential"
    monkeypatch.setattr(
        adapter.subprocess,
        "run",
        Mock(return_value=subprocess.CompletedProcess([], 7, "", private_stderr)),
    )
    with pytest.raises(ProviderUnavailableError) as caught:
        adapter._SubprocessClient().fetch(REQUEST, timeout=1)
    assert isinstance(caught.value.__cause__, adapter._RemoteError)
    assert private_stderr not in str(caught.value)
    assert private_stderr not in str(caught.value.__cause__)


@pytest.mark.parametrize(
    ("error_name", "expected_kind", "expected_attempts"),
    [
        ("Push2RateLimitError", "fetch", 1),
        ("SSLError", "fetch", 1),
        ("ProxyError", "fetch", 1),
        ("Timeout", "retryable", 3),
    ],
)
def test_real_transport_exception_classification_and_parent_retry_policy(
    monkeypatch: pytest.MonkeyPatch,
    error_name: str,
    expected_kind: str,
    expected_attempts: int,
) -> None:
    """Real third-party exception classes; no HTTP request is ever performed."""
    ak = pytest.importorskip("akshare")
    import akshare.utils.http as http
    import requests

    error_type = (
        http.Push2RateLimitError
        if error_name == "Push2RateLimitError"
        else getattr(requests.exceptions, error_name)
    )
    failure = error_type("explicitly synthetic offline exception")
    get = Mock(side_effect=failure)
    monkeypatch.setattr(http, "get", get)
    previous_timeout = ak.get_timeout()
    try:
        with pytest.raises(worker._WorkerFailure) as caught:
            worker._fetch(REQUEST, 30)
        assert caught.value.kind == expected_kind
        assert caught.value.__cause__ is failure
        assert http.get is get
    finally:
        ak.set_timeout(previous_timeout)

    reply = json.dumps({"error": caught.value.kind, "reason": caught.value.reason})
    run = Mock(return_value=subprocess.CompletedProcess([], 0, reply))
    sleep = Mock()
    monkeypatch.setattr(adapter.subprocess, "run", run)
    monkeypatch.setattr(adapter.time, "sleep", sleep)
    with pytest.raises(DataFetchError):
        adapter.AkshareDailyBarsProvider(max_attempts=3).fetch_daily(REQUEST)
    assert run.call_count == expected_attempts
    assert sleep.call_count == expected_attempts - 1
