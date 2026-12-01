"""Review point-in-time screening outcomes against the same synthetic watchlist."""

import argparse
import json
import sys
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from decimal import Decimal, DecimalException, localcontext
from enum import StrEnum
from itertools import pairwise
from typing import cast

from quantpilot.data.contracts import OHLCVBar, StockSymbol
from quantpilot.errors import DataValidationError, IndicatorCalculationError, QuantPilotError
from quantpilot.governance.contracts import aware
from quantpilot.indicators.precision import PRECISION_POLICY, indicator_context
from quantpilot.research.contracts import json_value
from quantpilot.screener.inputs import SyntheticBarVersion, SyntheticPool, exchange_close
from quantpilot.screener.service import ScreenReport, ScreenStatus, screen_pool

SAMPLE_VERSION = "synthetic-watchlist-review-v1"
HORIZONS = (5, 20)
THRESHOLD_CNY = Decimal(1000)
_START = date(2026, 1, 5)
_LAST_DATA_INDEX = 63
_REVIEW_DECISION_HOUR = timedelta(hours=1)
_PATTERN = (0, 3, 5, 1, -2, -4, -1)


def review_cutoff(day: date) -> datetime:
    """Return the fixed synthetic decision or expected outcome maturity time."""
    return exchange_close(day) + _REVIEW_DECISION_HOUR


DEFAULT_AS_OF = review_cutoff(date(2026, 4, 2))


@dataclass(frozen=True, slots=True)
class ReviewFixture:
    """A synthetic version log and its independently specified future schedule."""

    pool: SyntheticPool
    calendar: tuple[date, ...]
    decisions: tuple[date, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.pool, SyntheticPool) or not self.pool.symbols:
            raise DataValidationError("review requires a nonempty synthetic pool")
        for sequence in (self.calendar, self.decisions):
            if not isinstance(sequence, tuple) or not all(type(day) is date for day in sequence):
                raise DataValidationError("review dates must be tuples of calendar dates")
            if not sequence or any(left >= right for left, right in pairwise(sequence)):
                raise DataValidationError("review dates must be unique and in ascending order")
        if not set(self.decisions) <= set(self.calendar[: -max(HORIZONS)]):
            raise DataValidationError(
                "review decisions require scheduled endpoints for both horizons"
            )
        if not {version.bar.trade_date for version in self.pool.versions} <= set(self.calendar):
            raise DataValidationError("synthetic bar falls outside the review schedule")


class OutcomeStatus(StrEnum):
    OBSERVED = "observed"
    NOT_MATURE = "not_mature"
    MISSING = "missing_observation"


@dataclass(frozen=True, slots=True)
class Endpoint:
    """Expose the exact value and provenance used for one side of the observation."""

    price: Decimal
    snapshot_id: str
    revision: int
    available_at: datetime
    sealed_at: datetime

    @classmethod
    def from_version(cls, version: SyntheticBarVersion, price: Decimal) -> "Endpoint":
        """Bind the endpoint price to its selected synthetic version."""
        snapshot = version.snapshot
        return cls(
            price,
            snapshot.snapshot_id,
            snapshot.revision,
            snapshot.evidence.available_at,
            snapshot.sealed_at,
        )


@dataclass(frozen=True, slots=True)
class StockOutcome:
    symbol: StockSymbol
    status: OutcomeStatus
    missing_endpoints: tuple[str, ...]
    entry: Endpoint | None
    exit: Endpoint | None
    outcome_return: Decimal | None


@dataclass(frozen=True, slots=True)
class Coverage:
    total: int
    mature: int
    observed: int
    not_mature: int
    missing: int
    coverage: Decimal | None


@dataclass(frozen=True, slots=True)
class GroupResult:
    counts: Coverage
    mean_return: Decimal | None


@dataclass(frozen=True, slots=True)
class WindowReview:
    horizon: int
    entry_date: date
    exit_date: date
    mature_at: datetime
    selected: GroupResult
    baseline: GroupResult
    outcomes: tuple[StockOutcome, ...]

    def to_dict(self) -> dict[str, object]:
        """Serialize symbols in the same form as the screening report."""
        payload = cast(dict[str, object], json_value(self))
        rows = cast(list[dict[str, object]], payload["outcomes"])
        for row, outcome in zip(rows, self.outcomes, strict=True):
            row["symbol"] = str(outcome.symbol)
        return payload


@dataclass(frozen=True, slots=True)
class DecisionReview:
    screen: ScreenReport
    windows: tuple[WindowReview, ...]


@dataclass(frozen=True, slots=True)
class ReviewSummary:
    horizon: int
    paired_sessions: int
    selected_mean_return: Decimal | None
    baseline_mean_return: Decimal | None
    difference: Decimal | None
    selected: Coverage
    baseline: Coverage


@dataclass(frozen=True, slots=True)
class ScreeningCounts:
    total: int
    determined: int
    indeterminate: int
    selected: int


@dataclass(frozen=True, slots=True)
class ReviewReport:
    as_of: datetime
    symbols: tuple[StockSymbol, ...]
    summaries: tuple[ReviewSummary, ...]
    decisions: tuple[DecisionReview, ...]

    @property
    def screening(self) -> ScreeningCounts:
        """Count security × session rows at their original decision cutoff."""
        statuses = tuple(
            row.status for decision in self.decisions for row in decision.screen.results
        )
        total = len(statuses)
        indeterminate = statuses.count(ScreenStatus.INDETERMINATE)
        return ScreeningCounts(
            total, total - indeterminate, indeterminate, statuses.count(ScreenStatus.SELECTED)
        )

    def to_dict(self) -> dict[str, object]:
        """Include the original decision report and the outcome provenance separately."""
        with localcontext(indicator_context()):
            return {
                "sample_version": SAMPLE_VERSION,
                "is_synthetic": True,
                "measurement": "next_session_open_to_horizon_close_price_change",
                "precision_policy": PRECISION_POLICY,
                "as_of": self.as_of.isoformat(),
                "symbols": list(map(str, self.symbols)),
                "screening": json_value(self.screening),
                "summaries": json_value(self.summaries),
                "decisions": [
                    {
                        "screen": row.screen.to_dict(),
                        "windows": [window.to_dict() for window in row.windows],
                    }
                    for row in self.decisions
                ],
            }


def make_review_fixture() -> ReviewFixture:
    """Generate the frozen, independent panel of synthetic observations."""
    day = _START
    calendar: list[date] = []
    while len(calendar) < _LAST_DATA_INDEX + 1 + max(HORIZONS):
        if day.weekday() < 5:
            calendar.append(day)
        day += timedelta(days=1)
    symbols = tuple(StockSymbol.parse(f"990{index + 1:03}.SZ") for index in range(8))
    versions = []
    with localcontext(indicator_context()):
        for session, day in enumerate(calendar[: _LAST_DATA_INDEX + 1]):
            for index, symbol in enumerate(symbols):
                if (index, session) == (6, 43):
                    continue
                close_cents = 1000 + 41 * index + (2 - index % 5) * session
                close_cents += 17 * _PATTERN[(session + index) % len(_PATTERN)]
                open_cents = close_cents + (session + 2 * index) % 5 - 2
                bar = OHLCVBar(
                    symbol=symbol,
                    trade_date=day,
                    open=Decimal(open_cents).scaleb(-2),
                    high=Decimal(max(open_cents, close_cents) + 2).scaleb(-2),
                    low=Decimal(min(open_cents, close_cents) - 2).scaleb(-2),
                    close=Decimal(close_cents).scaleb(-2),
                    volume=100 + 25 * index + session,
                    amount=(
                        None
                        if (index, session) == (7, 27)
                        else Decimal(600 + 110 * index + 30 * ((session + 3 * index) % 7))
                    ),
                )
                arrival = review_cutoff(day)
                if (index, session) == (5, 39):
                    arrival += timedelta(hours=1)
                version = SyntheticBarVersion.create(bar, arrival)
                versions.append(version)
                if (index, session) == (0, 30):
                    updated = replace(
                        bar, close=bar.close + Decimal("0.01"), high=bar.high + Decimal("0.01")
                    )
                    versions.append(
                        SyntheticBarVersion.create(
                            updated,
                            review_cutoff(calendar[36]) + timedelta(hours=1),
                            previous=version,
                        )
                    )
    pool = SyntheticPool(symbols, tuple(sorted(versions, key=lambda v: v.snapshot.sealed_at)))
    return ReviewFixture(pool, tuple(calendar), tuple(calendar[19 : _LAST_DATA_INDEX + 1]))


def _mean(values: tuple[Decimal, ...]) -> Decimal | None:
    return sum(values, Decimal(0)) / len(values) if values else None


def _group(outcomes: tuple[StockOutcome, ...]) -> GroupResult:
    values = tuple(row.outcome_return for row in outcomes if row.outcome_return is not None)
    missing = sum(row.status == OutcomeStatus.MISSING for row in outcomes)
    mature = len(values) + missing
    counts = Coverage(
        total=len(outcomes),
        mature=mature,
        observed=len(values),
        not_mature=len(outcomes) - mature,
        missing=missing,
        coverage=Decimal(len(values)) / mature if mature else None,
    )
    return GroupResult(counts, _mean(values))


def _stock_outcome(
    symbol: StockSymbol,
    entry_date: date,
    exit_date: date,
    versions: dict[tuple[StockSymbol, date], SyntheticBarVersion],
    mature: bool,
) -> StockOutcome:
    if not mature:
        return StockOutcome(symbol, OutcomeStatus.NOT_MATURE, (), None, None, None)
    entry_version = versions.get((symbol, entry_date))
    exit_version = versions.get((symbol, exit_date))
    entry = Endpoint.from_version(entry_version, entry_version.bar.open) if entry_version else None
    exit = Endpoint.from_version(exit_version, exit_version.bar.close) if exit_version else None
    if entry is None or exit is None:
        missing = tuple(key for key, value in (("entry", entry), ("exit", exit)) if value is None)
        return StockOutcome(symbol, OutcomeStatus.MISSING, missing, entry, exit, None)
    value = exit.price / entry.price - 1
    return StockOutcome(symbol, OutcomeStatus.OBSERVED, (), entry, exit, value)


def _window(
    screen: ScreenReport,
    horizon: int,
    entry_date: date,
    exit_date: date,
    versions: dict[tuple[StockSymbol, date], SyntheticBarVersion],
    as_of: datetime,
) -> WindowReview:
    mature_at = review_cutoff(exit_date)
    outcomes = tuple(
        _stock_outcome(row.symbol, entry_date, exit_date, versions, as_of >= mature_at)
        for row in screen.results
    )
    selected = tuple(
        result
        for row, result in zip(screen.results, outcomes, strict=True)
        if row.status == ScreenStatus.SELECTED
    )
    return WindowReview(
        horizon, entry_date, exit_date, mature_at, _group(selected), _group(outcomes), outcomes
    )


def _summary(rows: tuple[DecisionReview, ...], horizon: int) -> ReviewSummary:
    windows = tuple(window for row in rows for window in row.windows if window.horizon == horizon)
    paired = tuple(
        (window.selected.mean_return, window.baseline.mean_return)
        for window in windows
        if window.selected.mean_return is not None and window.baseline.mean_return is not None
    )
    selected_mean = _mean(tuple(pair[0] for pair in paired))
    baseline_mean = _mean(tuple(pair[1] for pair in paired))
    selected = tuple(
        outcome
        for decision in rows
        for window in decision.windows
        if window.horizon == horizon
        for row, outcome in zip(decision.screen.results, window.outcomes, strict=True)
        if row.status == ScreenStatus.SELECTED
    )
    baseline = tuple(outcome for window in windows for outcome in window.outcomes)
    return ReviewSummary(
        horizon,
        len(paired),
        selected_mean,
        baseline_mean,
        selected_mean - baseline_mean
        if selected_mean is not None and baseline_mean is not None
        else None,
        _group(selected).counts,
        _group(baseline).counts,
    )


def evaluate_review(fixture: ReviewFixture, as_of: datetime = DEFAULT_AS_OF) -> ReviewReport:
    """Run the frozen rule at each decision cutoff, then join report-time outcomes."""
    if not isinstance(fixture, ReviewFixture):
        raise DataValidationError("review requires a ReviewFixture")
    try:
        as_of = aware(as_of, "as_of")
    except OverflowError as exc:
        raise DataValidationError("as_of is outside the supported UTC date range") from exc
    if as_of < review_cutoff(fixture.decisions[0]):
        return ReviewReport(
            as_of, fixture.pool.symbols, tuple(_summary((), h) for h in HORIZONS), ()
        )
    latest_day = next(day for day in reversed(fixture.calendar) if exchange_close(day) <= as_of)
    versions = {
        (version.bar.symbol, version.bar.trade_date): version
        for version in fixture.pool.known_versions(latest_day, as_of)
    }
    try:
        with localcontext(indicator_context()):
            decisions = []
            indexes = {day: index for index, day in enumerate(fixture.calendar)}
            for day in fixture.decisions:
                cutoff = review_cutoff(day)
                if cutoff > as_of:
                    break
                screen = screen_pool(fixture.pool, day, cutoff, THRESHOLD_CNY)
                position = indexes[day]
                windows = tuple(
                    _window(
                        screen,
                        horizon,
                        fixture.calendar[position + 1],
                        fixture.calendar[position + horizon],
                        versions,
                        as_of,
                    )
                    for horizon in HORIZONS
                )
                decisions.append(DecisionReview(screen, windows))
            rows = tuple(decisions)
            return ReviewReport(
                as_of,
                fixture.pool.symbols,
                tuple(_summary(rows, horizon) for horizon in HORIZONS),
                rows,
            )
    except DecimalException as exc:
        raise IndicatorCalculationError("review return exceeds the fixed Decimal policy") from exc


def main(argv: list[str] | None = None) -> int:
    """Print one reproducible synthetic review to stdout."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--as-of", type=datetime.fromisoformat, default=DEFAULT_AS_OF)
    args = parser.parse_args(argv)
    try:
        report = evaluate_review(make_review_fixture(), args.as_of)
    except QuantPilotError as exc:
        print(f"Review error: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report.to_dict(), allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
