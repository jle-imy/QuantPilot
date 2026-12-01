"""Explicit market CLI boundaries; all fetches here are offline test doubles."""

import json
from datetime import date
from decimal import Decimal

import pytest

from quantpilot.cli import main
from quantpilot.data import DailyBarsResult, OHLCVBar
from quantpilot.data.providers.akshare import AkshareDailyBarsProvider
from quantpilot.errors import DataFetchError, DataValidationError, ProviderUnavailableError

ARGS = ["fetch-daily", "--symbol", "600000.SH", "--start", "2024-01-02", "--end", "2024-01-05"]


def test_daily_cli_keeps_decimal_text_units_and_request(monkeypatch, capsys):
    def fetch(self, request):
        assert str(request.symbol) == "600000.SH"
        assert request.date_range.start == date(2024, 1, 2)
        bar = OHLCVBar(
            request.symbol,
            date(2024, 1, 2),
            Decimal("10.010"),
            Decimal("12.00"),
            Decimal("9.50"),
            Decimal("11.00"),
            123,
            Decimal("1234.5670"),
        )
        return DailyBarsResult(request, (bar,), "offline-cli-test", is_synthetic=True)

    monkeypatch.setattr(AkshareDailyBarsProvider, "fetch_daily", fetch)
    assert main(ARGS) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    payload = json.loads(captured.out)
    assert payload["schema"] == "quantpilot.daily-bars.v1"
    assert payload["is_synthetic"] is True and payload["provider"] == "offline-cli-test"
    assert payload["adjustment"] == "none" and payload["adjustment_as_of"] is None
    assert payload["units"] == {"price": "CNY/share", "volume": "share", "amount": "CNY"}
    assert payload["bars"][0]["open"] == "10.010"
    assert payload["bars"][0]["amount"] == "1234.5670"
    assert payload["bars"][0]["volume"] == 123


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (DataFetchError("upstream access restriction"), 3),
        (ProviderUnavailableError("install market extra"), 3),
        (DataValidationError("upstream identity mismatch"), 2),
    ],
)
def test_daily_cli_distinguishes_expected_errors(monkeypatch, capsys, error, code):
    def fetch(self, request):
        raise error

    monkeypatch.setattr(AkshareDailyBarsProvider, "fetch_daily", fetch)
    assert main(ARGS) == code
    captured = capsys.readouterr()
    assert not captured.out and str(error) in captured.err
    assert "Traceback" not in captured.err


@pytest.mark.parametrize("value", ["20240102", "2024-02-30", "2024-01-02T00:00:00"])
def test_daily_cli_rejects_bad_dates_before_fetch(monkeypatch, value):
    def forbidden(self, request):
        pytest.fail("invalid input reached provider")

    monkeypatch.setattr(AkshareDailyBarsProvider, "fetch_daily", forbidden)
    with pytest.raises(SystemExit) as caught:
        main([*ARGS[:4], value, *ARGS[5:]])
    assert caught.value.code == 2


@pytest.mark.parametrize("options", [["--timeout", "nan"], ["--attempts", "4"]])
def test_daily_cli_rejects_bad_transport_options_without_fetch(monkeypatch, capsys, options):
    def forbidden(self, request):
        pytest.fail("invalid input reached provider")

    monkeypatch.setattr(AkshareDailyBarsProvider, "fetch_daily", forbidden)
    assert main([*ARGS, *options]) == 2
    assert not capsys.readouterr().out


def test_daily_cli_rejects_unsupported_market_without_launching_worker(monkeypatch, capsys):
    from quantpilot.data.providers import akshare

    def forbidden(*args, **kwargs):
        pytest.fail("unsupported market launched worker")

    monkeypatch.setattr(akshare.subprocess, "run", forbidden)
    assert main([*ARGS[:2], "600000.BJ", *ARGS[3:]]) == 3
    assert "documented SH/SZ A-share scope" in capsys.readouterr().err
