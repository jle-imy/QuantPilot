"""Hand-calculated excess return and two-sided turnover on synchronized synthetic NAVs."""

from datetime import date
from decimal import Decimal as D
from decimal import localcontext

import pytest

from quantpilot.backtest.contracts import BacktestError
from quantpilot.backtest.rotation import AttributionPoint, attribute_rotation


def _point(day, portfolio, benchmark, traded=0):
    return AttributionPoint(date(2024, 1, day), D(portfolio), D(benchmark), D(traded))


def test_information_ratio_compound_excess_and_both_sides_of_turnover():
    points = (_point(2, 100, 100), _point(3, 110, 100, 40), _point(4, 110, 100, 55))
    result = attribute_rotation(points)
    assert result.cumulative_excess == (0, D(".10"), D(".10"))
    assert result.two_sided_turnover == D(".9")
    # Active returns +10%, 0%; sample variance .005 and daily arithmetic mean .05.
    with localcontext(prec=55):
        expected = D("12.6") / D("1.26").sqrt()
        assert abs(result.information_ratio - expected) < D("1e-30")
        assert abs(result.annualized_excess - (D("1.1") ** 126 - 1)) < D("1e-27")


def test_identical_path_zero_tracking_error_and_alignment_validation():
    points = (_point(2, 100, 100), _point(3, 90, 90), _point(4, 99, 99))
    result = attribute_rotation(points)
    assert result.information_ratio is None and result.annualized_excess == 0
    assert result.cumulative_excess == (0, 0, 0)
    assert attribute_rotation(points[:2]).annualized_excess is None
    with pytest.raises(BacktestError, match="递增"):
        attribute_rotation((points[0], points[0]))
    with pytest.raises(BacktestError, match="起始净值"):
        attribute_rotation((_point(2, 100, 99),))
