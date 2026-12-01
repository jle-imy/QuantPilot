from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

import pytest

from quantpilot.errors import DataValidationError
from quantpilot.screener.comparison import compare_thresholds, compare_times
from quantpilot.screener.inputs import SyntheticBarVersion
from quantpilot.screener.service import ScreenStatus, screen_pool
from quantpilot.screener.synthetic import DEMO_CUTOFF, DEMO_SCREEN_DATE, make_demo_pool


def test_delayed_receipt_and_window_shift_are_distinct() -> None:
    pool = make_demo_pool()
    late = pool.symbols[4]
    day, first = DEMO_SCREEN_DATE, DEMO_CUTOFF
    second = first + timedelta(hours=1)
    diff = compare_times(pool, late, day, first, day, second, Decimal(1000))
    assert diff.earlier.close is None and diff.later.close == 12
    assert diff.entered == (day,) and diff.dropped == (day - timedelta(days=40),)
    assert [v.bar.trade_date for v in diff.arrivals] == [day] and not diff.revisions
    only_window = compare_times(
        pool, late, day - timedelta(days=2), second, day, second, Decimal(1000)
    )
    assert only_window.entered == (day,) and not only_window.arrivals
    with pytest.raises(DataValidationError):
        compare_times(pool, late, day, second, day, first, Decimal(1000))


def test_revision_shows_both_changed_conditions_and_threshold_isolates_data() -> None:
    pool = make_demo_pool()
    day, first = DEMO_SCREEN_DATE, DEMO_CUTOFF
    symbol = pool.symbols[0]
    original = next(v for v in pool.versions if v.bar.symbol == symbol and v.bar.trade_date == day)
    later = first + timedelta(hours=2)
    price = Decimal(8)
    changed = replace(
        original.bar, open=price, close=price, low=price, high=price, amount=Decimal(1)
    )
    revision = SyntheticBarVersion.create(changed, later, previous=original)
    pool = replace(pool, versions=(*pool.versions, revision))
    diff = compare_times(pool, symbol, day, first, day, later, Decimal(1000))
    assert diff.revisions == ((original, revision),) and not diff.entered
    assert diff.earlier.status is ScreenStatus.SELECTED
    assert diff.later.reasons == ("close_not_above_sma20", "median_amount_below_threshold")
    report = screen_pool(pool, day, first, Decimal(1000))
    threshold = compare_thresholds(pool, report, Decimal(1001))
    assert threshold.exited == (symbol,) and not threshold.entered and len(threshold.unchanged) == 5
    zero = compare_thresholds(pool, report, Decimal(0))
    assert zero.entered == (pool.symbols[2],)
