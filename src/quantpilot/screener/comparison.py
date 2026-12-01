"""Compare observed input versions and isolate changes to a turnover threshold."""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from quantpilot.data.contracts import StockSymbol
from quantpilot.errors import DataValidationError
from quantpilot.screener.inputs import SyntheticBarVersion, SyntheticPool
from quantpilot.screener.service import ScreenReport, ScreenStatus, StockScreen
from quantpilot.screener.workspace import screen_watchlist


@dataclass(frozen=True)
class TimeComparison:
    earlier: StockScreen
    later: StockScreen
    arrivals: tuple[SyntheticBarVersion, ...]
    revisions: tuple[tuple[SyntheticBarVersion, SyntheticBarVersion], ...]
    entered: tuple[date, ...]
    dropped: tuple[date, ...]


def compare_times(
    pool: SyntheticPool,
    symbol: StockSymbol,
    earlier_day: date,
    earlier_cutoff: datetime,
    later_day: date,
    later_cutoff: datetime,
    threshold: Decimal,
) -> TimeComparison:
    """Use economic dates plus receipt evidence; never attribute a price move to a threshold."""
    earlier, _ = screen_watchlist(pool, (symbol,), earlier_day, earlier_cutoff, threshold)
    later, _ = screen_watchlist(pool, (symbol,), later_day, later_cutoff, threshold)
    if earlier_day > later_day or earlier_cutoff > later_cutoff or not earlier.results:
        raise DataValidationError("比较须使用已加载证券，起始日期及时点不能晚于当前值。")

    # Query both cutoffs against the *same* latest economic date to distinguish a
    # late receipt from moving the selected trading date forward.
    def known(cutoff: datetime) -> dict[date, SyntheticBarVersion]:
        return {
            v.bar.trade_date: v
            for v in pool.visible_versions(later_day, cutoff)
            if v.bar.symbol == symbol
        }

    before, after = known(earlier_cutoff), known(later_cutoff)
    first, second = earlier.results[0], later.results[0]
    left = {v.bar.trade_date for v in first.input_versions}
    right = {v.bar.trade_date for v in second.input_versions}
    return TimeComparison(
        first,
        second,
        tuple(after[d] for d in sorted(after.keys() - before.keys())),
        tuple(
            (before[d], after[d])
            for d in sorted(before.keys() & after.keys())
            if before[d].snapshot.snapshot_id != after[d].snapshot.snapshot_id
        ),
        tuple(sorted(right - left)),
        tuple(sorted(left - right)),
    )


@dataclass(frozen=True)
class ThresholdComparison:
    entered: tuple[StockSymbol, ...]
    exited: tuple[StockSymbol, ...]
    unchanged: tuple[StockSymbol, ...]


def compare_thresholds(
    pool: SyntheticPool, report: ScreenReport, proposed: Decimal
) -> ThresholdComparison:
    symbols = tuple(row.symbol for row in report.results)
    altered, _ = screen_watchlist(pool, symbols, report.screen_date, report.cutoff, proposed)
    new: list[StockSymbol] = []
    lost: list[StockSymbol] = []
    same: list[StockSymbol] = []
    for old, current in zip(report.results, altered.results, strict=True):
        if old.symbol != current.symbol or old.input_versions != current.input_versions:
            raise DataValidationError("两个门槛须使用同一份名单及行情版本。")
        if old.status == current.status:
            same.append(old.symbol)
        elif current.status is ScreenStatus.SELECTED:
            new.append(old.symbol)
        else:
            lost.append(old.symbol)
    return ThresholdComparison(tuple(new), tuple(lost), tuple(same))
