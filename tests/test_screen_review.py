"""Independent hand calculations for review horizons, groups, and time boundaries."""

import json
import subprocess
import sys
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from quantpilot.data.contracts import OHLCVBar, StockSymbol
from quantpilot.errors import DataValidationError
from quantpilot.screener.inputs import SyntheticBarVersion, SyntheticPool
from quantpilot.screener.review import (
    DEFAULT_AS_OF,
    OutcomeStatus,
    ReviewFixture,
    ReviewReport,
    evaluate_review,
    make_review_fixture,
    review_cutoff,
)
from quantpilot.screener.service import ScreenStatus

_DAYS = tuple(date(2026, 5, 1) + timedelta(days=index) for index in range(42))
_SYMBOLS = tuple(StockSymbol.parse(f"99100{index}.SZ") for index in range(1, 4))


def _fixture(*, late_exit: bool = False, missing_entry: bool = False) -> ReviewFixture:
    opens = {20: (10, 20, 10), 21: (20, 10, 10)}
    closes = {19: (12, 10, 10), 20: (13, 12, 10), 24: (12, 18, 14), 25: (18, 14, 8)}
    versions = []
    for index, day in enumerate(_DAYS):
        for item, symbol in enumerate(_SYMBOLS):
            if missing_entry and (index, item) == (20, 2):
                continue
            open_price = Decimal(opens.get(index, (10, 10, 10))[item])
            close = Decimal(closes.get(index, (10, 10, 10))[item])
            bar = OHLCVBar(
                symbol,
                day,
                open_price,
                max(open_price, close),
                min(open_price, close),
                close,
                100,
                None if (index, item) == (10, 2) else Decimal(1000),
            )
            receipt = review_cutoff(day)
            if late_exit and (index, item) == (24, 1):
                receipt += timedelta(hours=1)
            versions.append(SyntheticBarVersion.create(bar, receipt))
    return ReviewFixture(
        SyntheticPool(_SYMBOLS, tuple(sorted(versions, key=lambda v: v.snapshot.sealed_at))),
        _DAYS,
        (_DAYS[19], _DAYS[20]),
    )


def test_horizon_dates_baseline_members_and_equal_session_weights() -> None:
    result = evaluate_review(_fixture(), review_cutoff(_DAYS[25]))
    first, second = result.decisions
    assert [row.status for row in first.screen.results] == [
        ScreenStatus.SELECTED,
        ScreenStatus.NOT_SELECTED,
        ScreenStatus.INDETERMINATE,
    ]
    assert [row.status for row in second.screen.results] == [
        ScreenStatus.SELECTED,
        ScreenStatus.SELECTED,
        ScreenStatus.INDETERMINATE,
    ]
    five, twenty = first.windows
    assert (five.entry_date, five.exit_date) == (_DAYS[20], _DAYS[24])
    assert (twenty.entry_date, twenty.exit_date) == (_DAYS[20], _DAYS[39])
    assert [row.outcome_return for row in five.outcomes] == [
        Decimal("0.2"),
        Decimal("-0.1"),
        Decimal("0.4"),
    ]
    assert [row.outcome_return for row in second.windows[0].outcomes] == [
        Decimal("-0.1"),
        Decimal("0.4"),
        Decimal("-0.2"),
    ]
    assert five.baseline.counts.observed == 3 and five.selected.counts.observed == 1
    short, long = result.summaries
    assert short.paired_sessions == 2
    assert short.selected_mean_return == Decimal("0.175")
    assert short.baseline_mean_return == Decimal("0.1")
    assert short.difference == Decimal("0.075")
    assert long.paired_sessions == 0 and long.baseline.not_mature == 6
    assert long.baseline.coverage is None and long.difference is None


def test_pending_and_missing_use_fixed_endpoints_and_exact_cutoff() -> None:
    fixture = _fixture(late_exit=True, missing_entry=True)
    at = review_cutoff(_DAYS[24])
    before = evaluate_review(fixture, at - timedelta(microseconds=1))
    pending = before.decisions[0].windows[0]
    assert all(row.status == OutcomeStatus.NOT_MATURE for row in pending.outcomes)
    assert all(row.entry is row.exit is None for row in pending.outcomes)

    mature = evaluate_review(fixture, at)
    first = mature.decisions[0].windows[0]
    assert [row.status for row in first.outcomes] == [
        OutcomeStatus.OBSERVED,
        OutcomeStatus.MISSING,
        OutcomeStatus.MISSING,
    ]
    assert [row.missing_endpoints for row in first.outcomes] == [(), ("exit",), ("entry",)]
    assert first.outcomes[1].exit is None and first.outcomes[1].entry is not None
    assert first.outcomes[2].entry is None and first.outcomes[2].exit is not None
    assert (first.baseline.counts.observed, first.baseline.counts.missing) == (1, 2)
    assert mature.summaries[0].paired_sessions == 1
    assert mature.summaries[0].baseline_mean_return == Decimal("0.2")

    later = evaluate_review(fixture, at + timedelta(hours=1))
    changed = later.decisions[0].windows[0]
    assert changed.outcomes[1].status == OutcomeStatus.OBSERVED
    assert changed.outcomes[1].outcome_return == Decimal("-0.1")
    assert changed.outcomes[2] == first.outcomes[2]
    assert later.decisions[0].screen == mature.decisions[0].screen
    assert evaluate_review(fixture, at).to_dict() == mature.to_dict()


def test_endpoint_revision_does_not_rewrite_the_decision_or_an_earlier_report() -> None:
    fixture = _fixture()
    original = next(
        v
        for v in fixture.pool.versions
        if v.bar.symbol == _SYMBOLS[0] and v.bar.trade_date == _DAYS[24]
    )
    receipt = review_cutoff(_DAYS[-1]) + timedelta(hours=1)
    old = original.bar
    replacement = SyntheticBarVersion.create(
        OHLCVBar(
            old.symbol,
            old.trade_date,
            old.open,
            Decimal(14),
            old.low,
            Decimal(14),
            old.volume,
            old.amount,
        ),
        receipt,
        previous=original,
    )
    extended = ReviewFixture(
        SyntheticPool(fixture.pool.symbols, (*fixture.pool.versions, replacement)),
        fixture.calendar,
        fixture.decisions,
    )
    as_of = review_cutoff(_DAYS[25])
    early = evaluate_review(fixture, as_of)
    assert evaluate_review(extended, as_of).to_dict() == early.to_dict()
    new = evaluate_review(extended, receipt)
    assert new.decisions[0].screen == early.decisions[0].screen
    outcome = new.decisions[0].windows[0].outcomes[0]
    assert outcome.outcome_return == Decimal("0.4")
    assert outcome.entry is not None and outcome.entry.price == Decimal(10)
    assert outcome.exit is not None and outcome.exit.snapshot_id == replacement.snapshot.snapshot_id
    assert outcome.exit.revision == 2 and outcome.exit.available_at == receipt


def test_invalid_schedule_and_naive_as_of_are_rejected() -> None:
    fixture = _fixture()
    with pytest.raises(DataValidationError, match="scheduled endpoints"):
        ReviewFixture(fixture.pool, fixture.calendar, (_DAYS[-1],))
    with pytest.raises(DataValidationError, match="explicit timezone"):
        evaluate_review(fixture, review_cutoff(_DAYS[25]).replace(tzinfo=None))


@pytest.fixture(scope="module")
def default_report() -> ReviewReport:
    fixture = make_review_fixture()
    assert len(fixture.calendar) == 84 and len(fixture.pool.versions) == 512
    assert len(fixture.decisions) == 45 and review_cutoff(fixture.decisions[-1]) == DEFAULT_AS_OF
    return evaluate_review(fixture)


def test_default_cli_matches_frozen_report_and_retains_tail(
    tmp_path: Path, default_report: ReviewReport
) -> None:
    cli = subprocess.run(
        [sys.executable, "-B", "-m", "quantpilot.screener.review"],
        cwd=tmp_path,
        capture_output=True,
        timeout=30,
    )
    assert cli.returncode == 0, cli.stderr.decode()
    payload = json.loads(cli.stdout)
    assert payload == default_report.to_dict()
    assert payload["is_synthetic"] and len(payload["symbols"]) == 8
    assert payload["measurement"] == "next_session_open_to_horizon_close_price_change"
    assert payload["screening"] == {
        "total": 360,
        "determined": 338,
        "indeterminate": 22,
        "selected": 90,
    }
    assert payload["summaries"][0]["baseline"] == {
        "total": 360,
        "mature": 320,
        "observed": 318,
        "not_mature": 40,
        "missing": 2,
        "coverage": "0.99375",
    }
    assert payload["summaries"][1]["baseline"]["not_mature"] == 160
    assert all(
        row["status"] == "not_mature" for row in payload["decisions"][-1]["windows"][1]["outcomes"]
    )
    assert not cli.stderr and list(tmp_path.iterdir()) == []


def test_review_page_defaults_to_mature_trace_and_can_visit_pending_tail() -> None:
    app = AppTest.from_string(
        "from quantpilot.ui.screen_review import render_review\nrender_review()",
        default_timeout=30,
    ).run()
    assert not app.exception and not app.error
    assert any("筛选复盘" in header.value for header in app.header)
    (chart,) = app.get("plotly_chart")
    spec = json.loads(chart.proto.spec)
    assert spec["layout"]["yaxis"]["title"]["text"] == "价格涨跌幅"
    summary = app.dataframe[0].value
    assert summary["同期场次"].tolist() == [39, 24]
    assert summary["差值（百分点）"].tolist() == ["-2.32", "+0.76"]
    coverage = app.dataframe[1].value
    assert coverage["组别"].tolist() == ["入选组", "同期全池", "入选组", "同期全池"]
    assert coverage["已成熟"].tolist() == [79, 320, 46, 200]
    assert coverage["未成熟"].tolist() == [11, 40, 44, 160]
    assert coverage["缺观测"].tolist() == [1, 2, 1, 2]
    labels = [element.value for element in app.markdown]
    assert any(
        all(
            label in value for label in ("总应评估 360", "实际可判定 338", "不可判断 22", "入选 90")
        )
        for value in labels
    )
    assert any("已取得价格涨跌幅" in value for value in labels)
    assert any(
        "-2.32 个百分点" in item.value and "+0.76 个百分点" in item.value for item in app.caption
    )
    assert "snapshot_id" in app.json[1].value and "price_change" in app.json[1].value

    last = app.selectbox(key="review_session").options[-1]
    app.selectbox(key="review_session").set_value(last).run()
    assert not app.exception and not app.error
    assert any("未成熟" in element.value for element in app.markdown)
    app.sidebar.text_input(key="review_as_of").set_value("2026-04-02T16:00:00").run()
    assert app.error and not app.exception
    assert not app.dataframe and not app.get("plotly_chart")
