"""Point-in-time company research from self-authored filings and announcements."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, DecimalException, localcontext
from typing import Self

from quantpilot.data.contracts import StockSymbol
from quantpilot.governance.contracts import DataClass, GovernanceError, SourceIdentity, aware
from quantpilot.governance.temporal import (
    AvailabilityBasis,
    AvailabilityEvidence,
    PointInTimeSnapshot,
    evaluate_availability,
    validate_snapshot_chain,
)
from quantpilot.indicators.precision import indicator_context
from quantpilot.information.contracts import identifier, text_value
from quantpilot.research.contracts import content_hash
from quantpilot.screener.inputs import SyntheticBarVersion, exchange_close

_TZ = timezone(timedelta(hours=8))
_QUARTER_ENDS = {(3, 31), (6, 30), (9, 30), (12, 31)}
_POLICY_VERSION = "1"
_FINANCIAL_SOURCE = "screener-synthetic-filings"
_NOTICE_SOURCE = "screener-synthetic-disclosures"
_IDENTITIES = {
    source: SourceIdentity(
        "QuantPilot synthetic fixture author",
        "quantpilot-company-fixture",
        source,
        "synthetic",
        "synthetic_fixture",
        "local-generator:quantpilot.screener.company",
        "fixture-v1",
    ).identity_hash
    for source in (_FINANCIAL_SOURCE, _NOTICE_SOURCE)
}


@dataclass(frozen=True, slots=True)
class FinancialStatement:
    symbol: StockSymbol
    period_end: date
    net_profit_cny: Decimal | None = None
    annual_basic_eps_cny: Decimal | None = None

    def __post_init__(self) -> None:
        _validate_symbol(self.symbol)
        if (
            type(self.period_end) is not date
            or (self.period_end.month, self.period_end.day) not in _QUARTER_ENDS
        ):
            raise GovernanceError("financial period must end at a calendar quarter end")
        for value in (self.net_profit_cny, self.annual_basic_eps_cny):
            if value is not None and (not isinstance(value, Decimal) or not value.is_finite()):
                raise GovernanceError("financial values must be finite Decimals or missing")
        if self.period_end.month != 12 and self.annual_basic_eps_cny is not None:
            raise GovernanceError("annual basic EPS requires an annual financial period")


@dataclass(frozen=True, slots=True)
class Announcement:
    symbol: StockSymbol
    record_id: str
    disclosure_date: date
    title: str
    summary: str

    def __post_init__(self) -> None:
        _validate_symbol(self.symbol)
        identifier(self.record_id, "synthetic announcement id")
        if type(self.disclosure_date) is not date:
            raise GovernanceError("announcement disclosure requires an economic date")
        text_value(self.title, "title", 256)
        text_value(self.summary, "summary", 1024)
        if not self.title.strip() or not self.summary.strip():
            raise GovernanceError("announcement requires a title and a summary")


CompanyRecord = FinancialStatement | Announcement


def _validate_symbol(symbol: StockSymbol) -> None:
    if not isinstance(symbol, StockSymbol):
        raise GovernanceError("company record requires a stock symbol")
    symbol.__post_init__()


def _identity(record: CompanyRecord) -> tuple[str, str, date]:
    if isinstance(record, FinancialStatement):
        day = record.period_end
        return _FINANCIAL_SOURCE, f"filing:{record.symbol}:{day}", day
    if isinstance(record, Announcement):
        return (
            _NOTICE_SOURCE,
            f"announcement:{record.symbol}:{record.record_id}",
            record.disclosure_date,
        )
    raise GovernanceError("company record must be a financial statement or an announcement")


def _record_hash(record: CompanyRecord) -> str:
    with localcontext(indicator_context()):
        return content_hash(record)


@dataclass(frozen=True, slots=True)
class CompanyVersion:
    record: CompanyRecord
    snapshot: PointInTimeSnapshot

    def __post_init__(self) -> None:
        source, asset, day = _identity(self.record)
        self.record.__post_init__()
        snapshot = self.snapshot
        if not isinstance(snapshot, PointInTimeSnapshot):
            raise GovernanceError("company record requires a point-in-time snapshot")
        snapshot.__post_init__()
        evidence = snapshot.evidence
        if (
            snapshot.data_class is not DataClass.SYNTHETIC
            or snapshot.source_id != source
            or snapshot.source_identity != _IDENTITIES[source]
            or snapshot.policy_version != _POLICY_VERSION
            or snapshot.asset_id != asset
            or snapshot.content_hash != _record_hash(self.record)
            or evidence.economic_date != day
        ):
            raise GovernanceError("company snapshot must bind the synthetic source and record")
        disclosed = evidence.published_at
        if disclosed is None or disclosed.astimezone(_TZ).date() < day:
            raise GovernanceError("company disclosure cannot precede its economic date")
        if isinstance(self.record, Announcement) and disclosed.astimezone(_TZ).date() != day:
            raise GovernanceError("announcement economic date must match original disclosure date")
        if evidence.revision_at is not None and aware(evidence.revision_at) < aware(disclosed):
            raise GovernanceError("company revision cannot precede original disclosure")

    @classmethod
    def create(
        cls,
        record: CompanyRecord,
        *,
        disclosed_at: datetime,
        received_at: datetime,
        available_at: datetime,
        sealed_at: datetime,
        previous: CompanyVersion | None = None,
        revised_at: datetime | None = None,
    ) -> Self:
        """Construct an explicitly synthetic receipt, optionally for a later version."""
        source, asset, day = _identity(record)
        if previous is not None and (
            not isinstance(previous, CompanyVersion)
            or previous.snapshot.asset_id != asset
            or previous.snapshot.evidence.published_at != disclosed_at
        ):
            raise GovernanceError("company revision must preserve asset and original disclosure")
        revision = 1 if previous is None else previous.snapshot.revision + 1
        return cls(
            record,
            PointInTimeSnapshot(
                asset_id=asset,
                source_id=source,
                source_identity=_IDENTITIES[source],
                content_hash=_record_hash(record),
                policy_version=_POLICY_VERSION,
                data_class=DataClass.SYNTHETIC,
                revision=revision,
                supersedes=None if previous is None else previous.snapshot.snapshot_id,
                evidence=AvailabilityEvidence(
                    economic_date=day,
                    published_at=disclosed_at,
                    first_visible_at=None,
                    received_at=received_at,
                    available_at=available_at,
                    revision_at=revised_at,
                    revision_known_at=None if revised_at is None else received_at,
                    recorded_at=received_at,
                    basis=AvailabilityBasis.SYNTHETIC,
                    evidence_ref=f"synthetic-receipt:{asset}:{revision}",
                ),
                sealed_at=sealed_at,
            ),
        )


@dataclass(frozen=True, slots=True)
class CompanyBook:
    versions: tuple[CompanyVersion, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.versions, tuple):
            raise GovernanceError("company history requires a tuple of versions")
        for version in self.versions:
            if not isinstance(version, CompanyVersion):
                raise GovernanceError("company history requires synthetic company versions")
            version.__post_init__()
        snapshots = validate_snapshot_chain(tuple(version.snapshot for version in self.versions))
        published: dict[str, datetime | None] = {}
        for snapshot in snapshots:
            disclosure = snapshot.evidence.published_at
            if published.setdefault(snapshot.asset_id, disclosure) != disclosure:
                raise GovernanceError("company revision changed original disclosure time")
        if len(snapshots) != len(self.versions):
            by_id = {version.snapshot.snapshot_id: version for version in self.versions}
            object.__setattr__(self, "versions", tuple(by_id[s.snapshot_id] for s in snapshots))


@dataclass(frozen=True, slots=True)
class CompanyMetric:
    value: Decimal | None
    reasons: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class CompanyResearch:
    current: CompanyVersion | None
    comparable: CompanyVersion | None
    annual: CompanyVersion | None
    price: SyntheticBarVersion | None
    profit_yoy_pct: CompanyMetric
    static_pe: CompanyMetric
    announcements: tuple[CompanyVersion, ...]


def _profit_yoy(
    current: FinancialStatement | None, comparable: FinancialStatement | None
) -> CompanyMetric:
    if current is None:
        return CompanyMetric(None, ("missing_current_report",))
    profit = current.net_profit_cny
    if profit is None:
        return CompanyMetric(None, ("missing_current_profit",))
    if comparable is None:
        return CompanyMetric(None, ("missing_comparable_report",))
    prior = comparable.net_profit_cny
    if prior is None:
        return CompanyMetric(None, ("missing_comparable_profit",))
    if prior == 0:
        return CompanyMetric(None, ("zero_comparable_profit",))
    if prior < 0:
        return CompanyMetric(
            None, ("prior_loss_to_profit" if profit > 0 else "negative_comparable_profit",)
        )
    try:
        with localcontext(indicator_context()):
            return CompanyMetric((profit - prior) / prior * 100)
    except DecimalException:
        return CompanyMetric(None, ("numeric_range",))


def _static_pe(
    price: SyntheticBarVersion | None, annual: FinancialStatement | None
) -> CompanyMetric:
    reasons = ["missing_screen_close"] if price is None else []
    eps = None if annual is None else annual.annual_basic_eps_cny
    if annual is None:
        reasons.append("missing_annual_report")
    elif eps is None:
        reasons.append("missing_annual_eps")
    elif eps == 0:
        reasons.append("zero_annual_eps")
    elif eps < 0:
        reasons.append("negative_annual_eps")
    if reasons:
        return CompanyMetric(None, tuple(reasons))
    assert price is not None and eps is not None
    try:
        with localcontext(indicator_context()):
            return CompanyMetric(price.bar.close / eps)
    except DecimalException:
        return CompanyMetric(None, ("numeric_range",))


def company_research(
    book: CompanyBook,
    symbol: StockSymbol,
    screen_date: date,
    cutoff: datetime,
    price: SyntheticBarVersion | None,
) -> CompanyResearch:
    """Evaluate independent company context for the same date and cutoff as a screen."""
    if not isinstance(book, CompanyBook):
        raise GovernanceError("company research requires a synthetic company book")
    _validate_symbol(symbol)
    close_at = exchange_close(screen_date)
    try:
        instant = aware(cutoff, "cutoff")
    except OverflowError as exc:
        raise GovernanceError("cutoff is outside the supported UTC date range") from exc
    if instant < close_at:
        raise GovernanceError("company research cutoff cannot precede the synthetic close")
    if price is not None:
        if not isinstance(price, SyntheticBarVersion):
            raise GovernanceError("static PE requires a synthetic price version")
        price.__post_init__()
        if (
            price.bar.symbol != symbol
            or price.bar.trade_date != screen_date
            or aware(price.snapshot.sealed_at) > instant
            or not evaluate_availability(price.snapshot, instant).allowed
        ):
            raise GovernanceError("static PE price must be visible for this symbol and date")
    known: dict[str, CompanyVersion] = {}
    for version in book.versions:
        snapshot = version.snapshot
        if aware(snapshot.sealed_at) > instant:
            break
        if version.record.symbol != symbol:
            continue
        _, _, day = _identity(version.record)
        if day <= screen_date and evaluate_availability(snapshot, instant).allowed:
            known[snapshot.asset_id] = version
    statements: dict[date, tuple[FinancialStatement, CompanyVersion]] = {}
    notices: list[tuple[date, str, CompanyVersion]] = []
    for version in known.values():
        record = version.record
        if isinstance(record, FinancialStatement):
            statements[record.period_end] = (record, version)
        else:
            notices.append((record.disclosure_date, record.record_id, version))
    latest = max(statements, default=None)
    current, current_version = statements.get(latest, (None, None)) if latest else (None, None)
    comparable, comparable_version = (
        statements.get(latest.replace(year=latest.year - 1), (None, None))
        if latest is not None and latest.year > 1
        else (None, None)
    )
    annual_day = max((day for day in statements if day.month == 12), default=None)
    annual, annual_version = (
        statements.get(annual_day, (None, None)) if annual_day else (None, None)
    )
    return CompanyResearch(
        current=current_version,
        comparable=comparable_version,
        annual=annual_version,
        price=price,
        profit_yoy_pct=_profit_yoy(current, comparable),
        static_pe=_static_pe(price, annual),
        announcements=tuple(
            row[2] for row in sorted(notices, key=lambda row: row[:2], reverse=True)
        ),
    )


def _fixture_time(value: str) -> datetime:
    return datetime.fromisoformat(value).replace(tzinfo=_TZ)


def _fixture_version(
    record: CompanyRecord,
    *,
    disclosed: str,
    received: str,
    available: str | None = None,
    sealed: str | None = None,
    previous: CompanyVersion | None = None,
    revised: str | None = None,
) -> CompanyVersion:
    return CompanyVersion.create(
        record,
        disclosed_at=_fixture_time(disclosed),
        received_at=_fixture_time(received),
        available_at=_fixture_time(available or received),
        sealed_at=_fixture_time(sealed or available or received),
        previous=previous,
        revised_at=None if revised is None else _fixture_time(revised),
    )


def make_company_book() -> CompanyBook:
    """Return the complete, fixed, self-authored company history for the workspace."""
    complete = StockSymbol.parse("000001.SZ")
    incomplete = StockSymbol.parse("000005.SZ")
    current = FinancialStatement(complete, date(2026, 3, 31), Decimal("1200"))
    current_version = _fixture_version(
        current,
        disclosed="2026-04-30T14:00",
        received="2026-04-30T15:30",
        available="2026-04-30T15:50",
        sealed="2026-04-30T16:00",
    )
    late = Announcement(
        complete,
        "sample-operations",
        date(2026, 4, 30),
        "合成经营进展公告",
        "演示证券完成样本产品的首批试制，后续进度将在后续公告披露。",
    )
    late_version = _fixture_version(
        late,
        disclosed="2026-04-30T14:00",
        received="2026-04-30T16:30",
        available="2026-04-30T16:45",
        sealed="2026-04-30T17:00",
    )
    return CompanyBook(
        (
            _fixture_version(
                FinancialStatement(complete, date(2025, 3, 31), Decimal("1000")),
                disclosed="2025-04-29T13:00",
                received="2025-04-29T15:00",
            ),
            _fixture_version(
                FinancialStatement(complete, date(2025, 12, 31), Decimal("4700"), Decimal("0.8")),
                disclosed="2026-04-14T15:00",
                received="2026-04-14T16:00",
            ),
            _fixture_version(
                FinancialStatement(incomplete, date(2025, 12, 31), Decimal("1500")),
                disclosed="2026-04-21T15:00",
                received="2026-04-21T16:00",
            ),
            _fixture_version(
                Announcement(
                    complete,
                    "sample-board-meeting",
                    date(2026, 4, 29),
                    "合成董事会会议公告",
                    "演示证券审阅了季度经营情况及合成年度工作的计划。",
                ),
                disclosed="2026-04-29T14:00",
                received="2026-04-29T16:00",
            ),
            _fixture_version(
                FinancialStatement(incomplete, date(2026, 3, 31), Decimal("450")),
                disclosed="2026-04-30T14:00",
                received="2026-04-30T15:35",
            ),
            current_version,
            late_version,
            _fixture_version(
                replace(current, net_profit_cny=Decimal("1250")),
                disclosed="2026-04-30T14:00",
                received="2026-04-30T17:45",
                available="2026-04-30T17:55",
                sealed="2026-04-30T18:00",
                previous=current_version,
                revised="2026-04-30T17:30",
            ),
            _fixture_version(
                replace(late, summary="演示证券修正试制范围，本次只涉及其中一条样本产线。"),
                disclosed="2026-04-30T14:00",
                received="2026-04-30T18:20",
                available="2026-04-30T18:35",
                sealed="2026-04-30T18:45",
                previous=late_version,
                revised="2026-04-30T18:10",
            ),
        )
    )
