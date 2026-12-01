"""Synthetic company context with receipt, seal and revision boundaries."""

from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal, localcontext

import pytest

from quantpilot.data.contracts import StockSymbol
from quantpilot.governance.contracts import DataClass, GovernanceError
from quantpilot.screener.company import (
    Announcement,
    CompanyBook,
    CompanyVersion,
    FinancialStatement,
    company_research,
    make_company_book,
)
from quantpilot.screener.inputs import SyntheticBarVersion
from quantpilot.screener.synthetic import DEMO_CUTOFF, DEMO_SCREEN_DATE, make_demo_pool

_SYMBOL = StockSymbol.parse("000001.SZ")
_LATE = StockSymbol.parse("000005.SZ")


def _price(symbol: StockSymbol = _SYMBOL) -> SyntheticBarVersion:
    return next(
        version
        for version in make_demo_pool().versions
        if version.bar.symbol == symbol and version.bar.trade_date == DEMO_SCREEN_DATE
    )


def _filing(
    day: date, profit: Decimal | None, eps: Decimal | None, received: datetime
) -> CompanyVersion:
    return CompanyVersion.create(
        FinancialStatement(_SYMBOL, day, profit, eps),
        disclosed_at=received,
        received_at=received,
        available_at=received,
        sealed_at=received,
    )


def test_demo_company_and_opinion_independent_replay() -> None:
    book = make_company_book()
    price = _price()
    company = company_research(book, _SYMBOL, DEMO_SCREEN_DATE, DEMO_CUTOFF, price)
    assert company.profit_yoy_pct.value == Decimal("20")
    assert company.static_pe.value == Decimal("15")
    assert company.profit_yoy_pct.reasons == company.static_pe.reasons == ()
    assert company.current is not None and isinstance(company.current.record, FinancialStatement)
    assert company.current.record.period_end == date(2026, 3, 31)
    assert company.current.snapshot.sealed_at == DEMO_CUTOFF
    assert company.comparable is not None and company.annual is not None
    assert company.comparable.snapshot.evidence.economic_date == date(2025, 3, 31)
    assert company.annual.snapshot.evidence.economic_date == date(2025, 12, 31)
    assert company.annual.snapshot.data_class is DataClass.SYNTHETIC
    assert company.price == price
    assert len(company.announcements) == 1

    one_hour = DEMO_CUTOFF + timedelta(hours=1)
    for cutoff in (
        DEMO_CUTOFF + timedelta(minutes=29),
        DEMO_CUTOFF + timedelta(minutes=30),
        DEMO_CUTOFF + timedelta(minutes=45),
        one_hour - timedelta(microseconds=1),
    ):
        assert company_research(book, _SYMBOL, DEMO_SCREEN_DATE, cutoff, price) == company

    at_seal = company_research(book, _SYMBOL, DEMO_SCREEN_DATE, one_hour, price)
    assert len(at_seal.announcements) == 2
    added = at_seal.announcements[0]
    assert isinstance(added.record, Announcement)
    assert added.record.record_id == "sample-operations"
    assert added.snapshot.evidence.published_at == DEMO_CUTOFF - timedelta(hours=2)
    assert added.snapshot.evidence.received_at == DEMO_CUTOFF + timedelta(minutes=30)
    assert added.snapshot.evidence.available_at == DEMO_CUTOFF + timedelta(minutes=45)
    assert added.snapshot.sealed_at == one_hour

    before_revision = company_research(
        book, _SYMBOL, DEMO_SCREEN_DATE, DEMO_CUTOFF + timedelta(minutes=119), price
    )
    assert before_revision == at_seal
    revised_profit = company_research(
        book, _SYMBOL, DEMO_SCREEN_DATE, DEMO_CUTOFF + timedelta(hours=2), price
    )
    assert revised_profit.profit_yoy_pct.value == Decimal("25")
    assert revised_profit.current is not None and revised_profit.current.snapshot.revision == 2
    assert revised_profit.current.snapshot.supersedes == company.current.snapshot.snapshot_id
    assert revised_profit.announcements == at_seal.announcements

    revised_notice = company_research(
        book, _SYMBOL, DEMO_SCREEN_DATE, DEMO_CUTOFF + timedelta(minutes=165), price
    ).announcements[0]
    assert revised_notice.snapshot.revision == 2
    assert revised_notice.snapshot.supersedes == added.snapshot.snapshot_id
    assert revised_notice.record != added.record
    assert company_research(book, _SYMBOL, DEMO_SCREEN_DATE, DEMO_CUTOFF, price) == company


def test_late_close_and_financial_gaps_are_independent() -> None:
    book = make_company_book()
    price = _price(_LATE)
    before = company_research(book, _LATE, DEMO_SCREEN_DATE, DEMO_CUTOFF, None)
    assert before.current is not None and before.comparable is None
    assert before.profit_yoy_pct.reasons == ("missing_comparable_report",)
    assert before.static_pe.reasons == ("missing_screen_close", "missing_annual_eps")
    assert before.announcements == ()
    with pytest.raises(GovernanceError, match="price must be visible"):
        company_research(book, _LATE, DEMO_SCREEN_DATE, DEMO_CUTOFF, price)

    later = DEMO_CUTOFF + timedelta(hours=1)
    after = company_research(book, _LATE, DEMO_SCREEN_DATE, later, price)
    assert after.static_pe.value is None
    assert after.static_pe.reasons == ("missing_annual_eps",)
    assert after.profit_yoy_pct == before.profit_yoy_pct
    with pytest.raises(GovernanceError, match="price must be visible"):
        company_research(book, _SYMBOL, DEMO_SCREEN_DATE, later, price)


@pytest.mark.parametrize(
    ("current", "prior", "expected", "reasons"),
    [
        (Decimal("0"), Decimal("100"), Decimal("-100"), ()),
        (Decimal("-50"), Decimal("100"), Decimal("-150"), ()),
        (Decimal("50"), Decimal("0"), None, ("zero_comparable_profit",)),
        (Decimal("50"), Decimal("-100"), None, ("prior_loss_to_profit",)),
        (Decimal("-50"), Decimal("-100"), None, ("negative_comparable_profit",)),
        (Decimal("50"), None, None, ("missing_comparable_profit",)),
        (None, Decimal("100"), None, ("missing_current_profit",)),
    ],
)
def test_profit_yoy_missing_zero_and_loss_cases(
    current: Decimal | None,
    prior: Decimal | None,
    expected: Decimal | None,
    reasons: tuple[str, ...],
) -> None:
    book = CompanyBook(
        (
            _filing(date(2025, 3, 31), prior, None, DEMO_CUTOFF - timedelta(days=360)),
            _filing(
                date(2025, 12, 31), Decimal("500"), Decimal("1"), DEMO_CUTOFF - timedelta(days=10)
            ),
            _filing(date(2026, 3, 31), current, None, DEMO_CUTOFF),
        )
    )
    with localcontext() as context:
        context.prec = 1
        result = company_research(book, _SYMBOL, DEMO_SCREEN_DATE, DEMO_CUTOFF, None)
    assert result.profit_yoy_pct.value == expected
    assert result.profit_yoy_pct.reasons == reasons


@pytest.mark.parametrize(
    ("current_eps", "reason"),
    [
        (None, "missing_annual_eps"),
        (Decimal("0"), "zero_annual_eps"),
        (Decimal("-0.4"), "negative_annual_eps"),
    ],
)
def test_pe_does_not_fall_back_to_earlier_positive_eps(
    current_eps: Decimal | None, reason: str
) -> None:
    earlier = _filing(
        date(2024, 12, 31), Decimal("500"), Decimal("1"), DEMO_CUTOFF - timedelta(days=365)
    )
    latest = _filing(date(2025, 12, 31), Decimal("200"), current_eps, DEMO_CUTOFF)
    company = company_research(
        CompanyBook((earlier, latest)), _SYMBOL, DEMO_SCREEN_DATE, DEMO_CUTOFF, _price()
    )
    assert company.annual == latest
    assert company.static_pe.value is None
    assert company.static_pe.reasons == (reason,)


def test_later_economic_date_and_other_company_are_excluded() -> None:
    book = make_company_book()
    tomorrow = DEMO_SCREEN_DATE + timedelta(days=1)
    cutoff = DEMO_CUTOFF + timedelta(days=1)
    announcement = Announcement(_SYMBOL, "tomorrow", tomorrow, "合成计划", "明日样本内容。")
    future = CompanyVersion.create(
        announcement, disclosed_at=cutoff, received_at=cutoff, available_at=cutoff, sealed_at=cutoff
    )
    extended = CompanyBook((*book.versions, future))
    assert company_research(extended, _SYMBOL, DEMO_SCREEN_DATE, cutoff, None) == company_research(
        book, _SYMBOL, DEMO_SCREEN_DATE, cutoff, None
    )
    assert future in company_research(extended, _SYMBOL, tomorrow, cutoff, None).announcements
    assert future not in company_research(extended, _LATE, tomorrow, cutoff, None).announcements


def test_financial_content_and_period_must_match_the_receipt() -> None:
    first = make_company_book().versions[0]
    assert isinstance(first.record, FinancialStatement)
    with pytest.raises(GovernanceError, match="bind the synthetic source and record"):
        replace(first, record=replace(first.record, net_profit_cny=Decimal("2500")))
    with pytest.raises(GovernanceError, match="cannot precede its economic date"):
        _filing(date(2026, 6, 30), Decimal("500"), None, DEMO_CUTOFF)
