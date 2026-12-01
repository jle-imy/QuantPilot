"""Offline contract revalidation and descriptive quality/revision reports."""

from dataclasses import dataclass
from datetime import date

from quantpilot.data.contracts import (
    DailyBarsRequest,
    DailyBarsResult,
    DateRange,
    OHLCVBar,
    StockSymbol,
)
from quantpilot.errors import DataValidationError


@dataclass(frozen=True, slots=True)
class QualityIssue:
    code: str
    message: str
    dates: tuple[date, ...] = ()


@dataclass(frozen=True, slots=True)
class QualityReport:
    row_count: int
    first_date: date | None
    last_date: date | None
    warnings: tuple[QualityIssue, ...]
    unknowns: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class RevisionReport:
    added_dates: tuple[date, ...]
    removed_dates: tuple[date, ...]
    changed_dates: tuple[date, ...]
    adjustment_snapshot_changed: bool
    previous_adjustment_as_of: date | None
    current_adjustment_as_of: date | None

    @property
    def changed(self) -> bool:
        """Whether either daily values or adjustment snapshot changed."""
        return bool(
            self.added_dates
            or self.removed_dates
            or self.changed_dates
            or self.adjustment_snapshot_changed
        )


def _symbol(value: StockSymbol) -> StockSymbol:
    if not isinstance(value, StockSymbol):
        raise DataValidationError("symbol must be a StockSymbol")
    return StockSymbol(value.code, value.market)


def revalidate_result(result: DailyBarsResult) -> DailyBarsResult:
    """Reconstruct every nested contract, including frozen objects altered externally."""
    if not isinstance(result, DailyBarsResult):
        raise DataValidationError("result must be a DailyBarsResult")
    original_request = result.request
    if not isinstance(original_request, DailyBarsRequest):
        raise DataValidationError("result request must be a DailyBarsRequest")
    original_range = original_request.date_range
    if not isinstance(original_range, DateRange):
        raise DataValidationError("request date range must be a DateRange")
    request = DailyBarsRequest(
        _symbol(original_request.symbol),
        DateRange(original_range.start, original_range.end),
        original_request.adjustment,
    )
    if not isinstance(result.bars, tuple):
        raise DataValidationError("result bars must be a tuple")
    bars: list[OHLCVBar] = []
    for bar in result.bars:
        if not isinstance(bar, OHLCVBar):
            raise DataValidationError("result bars must contain only OHLCVBar values")
        bars.append(
            OHLCVBar(
                _symbol(bar.symbol),
                bar.trade_date,
                bar.open,
                bar.high,
                bar.low,
                bar.close,
                bar.volume,
                bar.amount,
            )
        )
    return DailyBarsResult(
        request,
        tuple(bars),
        result.provider,
        result.is_synthetic,
        result.adjustment_as_of,
    )


def assess_quality(result: DailyBarsResult) -> QualityReport:
    """Describe observations without inventing trading days or repairing values."""
    checked = revalidate_result(result)
    warnings: list[QualityIssue] = []
    for code, message, dates in (
        (
            "zero_volume",
            "Zero volume is retained; trading status has not been established.",
            tuple(bar.trade_date for bar in checked.bars if bar.volume == 0),
        ),
        (
            "missing_amount",
            "Amount is unavailable; it is not estimated from price and volume.",
            tuple(bar.trade_date for bar in checked.bars if bar.amount is None),
        ),
    ):
        if dates:
            warnings.append(QualityIssue(code, message, dates))
    return QualityReport(
        len(checked.bars),
        checked.bars[0].trade_date if checked.bars else None,
        checked.bars[-1].trade_date if checked.bars else None,
        tuple(warnings),
        (
            "Trading calendar, listing and suspension status are unavailable; "
            "missing dates and interval completeness cannot be classified.",
            "No independent authoritative source cross-check establishes historical accuracy.",
            "Observation time does not establish historical availability of these values.",
        ),
    )


def compare_results(previous: DailyBarsResult, current: DailyBarsResult) -> RevisionReport:
    """Compare matching requests and provenance without merging or correcting data."""
    before, after = revalidate_result(previous), revalidate_result(current)
    if (
        before.request != after.request
        or before.provider != after.provider
        or before.is_synthetic != after.is_synthetic
    ):
        raise DataValidationError(
            "comparison requires identical request, provider and synthetic flag"
        )
    old = {bar.trade_date: bar for bar in before.bars}
    new = {bar.trade_date: bar for bar in after.bars}
    return RevisionReport(
        tuple(sorted(new.keys() - old.keys())),
        tuple(sorted(old.keys() - new.keys())),
        tuple(sorted(day for day in old.keys() & new.keys() if old[day] != new[day])),
        before.adjustment_as_of != after.adjustment_as_of,
        before.adjustment_as_of,
        after.adjustment_as_of,
    )
