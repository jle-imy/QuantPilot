"""Read-only watchlist and detail adapters for the synthetic screening workspace."""

from datetime import UTC, date, datetime
from decimal import Decimal

from quantpilot.analysis_view import AnalysisSource
from quantpilot.data.contracts import DailyBarsRequest, DailyBarsResult, DateRange, StockSymbol
from quantpilot.errors import DataValidationError
from quantpilot.indicators.contracts import InputProvenance
from quantpilot.research.contracts import content_hash
from quantpilot.screener.inputs import SyntheticPool
from quantpilot.screener.service import ScreenReport, screen_pool


def screen_watchlist(
    pool: SyntheticPool,
    symbols: tuple[StockSymbol, ...],
    screen_date: date,
    cutoff: datetime,
    threshold: Decimal,
) -> tuple[ScreenReport, tuple[StockSymbol, ...]]:
    """Screen requested loaded members and return unknown symbols in first-requested order."""
    if not isinstance(pool, SyntheticPool):
        raise DataValidationError("pool must be an explicit SyntheticPool")
    if not isinstance(symbols, tuple) or any(not isinstance(s, StockSymbol) for s in symbols):
        raise DataValidationError("watchlist must be a tuple of StockSymbol values")
    for symbol in symbols:
        symbol.__post_init__()
    requested = tuple(dict.fromkeys(symbols))
    members = set(pool.symbols)
    loaded = tuple(symbol for symbol in requested if symbol in members)
    unknown = tuple(symbol for symbol in requested if symbol not in members)
    loaded_set = set(loaded)
    subset = SyntheticPool(
        loaded, tuple(v for v in pool.versions if v.bar.symbol in loaded_set), pool.source_id
    )
    return screen_pool(subset, screen_date, cutoff, threshold), unknown


def detail_source(
    pool: SyntheticPool, symbol: StockSymbol, screen_date: date, cutoff: datetime
) -> AnalysisSource:
    """Adapt one loaded member's full visible history to the read-only analysis service."""
    if not isinstance(pool, SyntheticPool):
        raise DataValidationError("pool must be an explicit SyntheticPool")
    if not isinstance(symbol, StockSymbol) or symbol not in pool.symbols:
        raise DataValidationError("detail requires a symbol loaded in the synthetic pool")
    versions = sorted(
        (
            version
            for version in pool.known_versions(screen_date, cutoff)
            if version.bar.symbol == symbol
        ),
        key=lambda version: version.bar.trade_date,
    )
    bars = tuple(version.bar for version in versions)
    start = bars[0].trade_date if bars else screen_date
    snapshot_ids = tuple(version.snapshot.snapshot_id for version in versions)
    digest = content_hash((pool.source_id, str(symbol), snapshot_ids))
    last_receipt = max(
        (v.snapshot.evidence.received_at.astimezone(UTC) for v in versions), default=None
    )
    return AnalysisSource(
        DailyBarsResult(
            request=DailyBarsRequest(symbol, DateRange(start, screen_date)),
            bars=bars,
            provider=pool.source_id,
            is_synthetic=True,
        ),
        InputProvenance(
            revision=f"screener-snapshots:{digest}",
            source_content_hash=digest,
            observed_at=last_receipt,
        ),
    )
