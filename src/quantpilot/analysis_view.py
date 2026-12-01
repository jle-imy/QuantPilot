"""Read-only research snapshots and session reuse, independent of visualization libraries."""

import hashlib
import json
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, localcontext
from pathlib import Path

from quantpilot.data.cache.codec import decode_record, encode_record
from quantpilot.data.cache.models import CacheIdentity, CacheState
from quantpilot.data.cache.service import CachedDailyBarsService
from quantpilot.data.cache.store import LocalDailyBarsCache
from quantpilot.data.contracts import (
    DailyBarsRequest,
    DailyBarsResult,
    DateRange,
    OHLCVBar,
    StockSymbol,
)
from quantpilot.data.quality import QualityReport, assess_quality, revalidate_result
from quantpilot.data.serialization import daily_result_as_dict
from quantpilot.errors import DataValidationError
from quantpilot.indicators.contracts import (
    INPUT_HASH_SCHEMA,
    IndicatorRequest,
    IndicatorResult,
    InputProvenance,
    revalidate_provenance,
    revalidate_request,
)
from quantpilot.indicators.engine import calculate_many
from quantpilot.indicators.precision import indicator_context


@dataclass(frozen=True, slots=True)
class AnalysisSource:
    data: DailyBarsResult
    provenance: InputProvenance = InputProvenance()
    cache_state: CacheState | None = None
    stale_reason: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "data", revalidate_result(self.data))
        object.__setattr__(self, "provenance", revalidate_provenance(self.provenance))
        if self.cache_state not in (None, CacheState.HIT, CacheState.STALE):
            raise DataValidationError("only HIT or explicitly accepted STALE has display data")
        if self.cache_state is not None and not isinstance(self.cache_state, CacheState):
            raise DataValidationError("cache_state must be CacheState or None")
        if self.stale_reason is not None and (
            self.cache_state is not CacheState.STALE
            or not isinstance(self.stale_reason, str)
            or not self.stale_reason.strip()
        ):
            raise DataValidationError("stale_reason requires STALE and a nonempty string")
        p = self.provenance
        if self.cache_state is not None and (
            p.revision is None or p.source_content_hash is None or p.observed_at is None
        ):
            raise DataValidationError(
                "cache display requires actual revision, hash and observation"
            )


def _source(source: AnalysisSource) -> AnalysisSource:
    if not isinstance(source, AnalysisSource):
        raise DataValidationError("source must be AnalysisSource")
    return AnalysisSource(source.data, source.provenance, source.cache_state, source.stale_reason)


def _input_hash(data: DailyBarsResult) -> str:
    payload = {"schema": INPUT_HASH_SCHEMA, "data": daily_result_as_dict(data)}
    return hashlib.sha256(
        json.dumps(
            payload, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode("utf-8")
    ).hexdigest()


@dataclass(frozen=True, slots=True)
class AnalysisView:
    source: AnalysisSource
    indicators: tuple[IndicatorResult, ...]
    quality: QualityReport

    def __post_init__(self) -> None:
        source = _source(self.source)
        object.__setattr__(self, "source", source)
        if not isinstance(self.indicators, tuple):
            raise DataValidationError("indicators must be an immutable tuple")
        data = source.data
        expected_hash = _input_hash(data)
        dates = tuple(bar.trade_date for bar in data.bars)
        copied: list[IndicatorResult] = []
        for result in self.indicators:
            if not isinstance(result, IndicatorResult):
                raise DataValidationError("indicators must contain IndicatorResult")
            checked = IndicatorResult(
                result.request, result.input_metadata, result.dates, result.series
            )
            metadata = checked.input_metadata
            if (
                checked.dates != dates
                or metadata.data_request != data.request
                or metadata.provider != data.provider
                or metadata.is_synthetic != data.is_synthetic
                or metadata.adjustment_as_of != data.adjustment_as_of
                or metadata.input_hash != expected_hash
                or metadata.provenance != source.provenance
            ):
                raise DataValidationError(
                    "indicator dates or source identity do not match the view"
                )
            copied.append(checked)
        if len({r.request.name for r in copied}) != len(copied):
            raise DataValidationError("one definition per indicator name is supported")
        object.__setattr__(self, "indicators", tuple(copied))
        actual_quality = assess_quality(data)
        if self.quality != actual_quality:
            raise DataValidationError("quality report does not match input data")
        object.__setattr__(self, "quality", actual_quality)


def validate_view(view: AnalysisView) -> AnalysisView:
    """Revalidate immutable models at the visualization boundary without recalculating math."""
    if not isinstance(view, AnalysisView):
        raise DataValidationError("view must be AnalysisView")
    return AnalysisView(view.source, view.indicators, view.quality)


def _requests(requests: tuple[IndicatorRequest, ...]) -> tuple[IndicatorRequest, ...]:
    if not isinstance(requests, tuple):
        raise DataValidationError("requests must be an immutable tuple")
    checked = tuple(revalidate_request(request) for request in requests)
    if len({r.name for r in checked}) != len(checked):
        raise DataValidationError("one definition per indicator name is supported")
    return checked


def build_view(source: AnalysisSource, requests: tuple[IndicatorRequest, ...]) -> AnalysisView:
    """Calculate complete history once; display selection belongs to the chart boundary."""
    checked = _source(source)
    results = calculate_many(checked.data, _requests(requests), provenance=checked.provenance)
    return AnalysisView(checked, results, assess_quality(checked.data))


class AnalysisSession:
    """Bounded one-snapshot reuse; no cross-session global or disk cache."""

    def __init__(self) -> None:
        self._view: AnalysisView | None = None
        self._requests: tuple[IndicatorRequest, ...] = ()

    def resolve(
        self, source: AnalysisSource, requests: tuple[IndicatorRequest, ...]
    ) -> AnalysisView:
        """Reuse math only for equal full content, provenance and semantic parameters."""
        source = _source(source)
        requests = _requests(requests)
        previous = self._view
        if (
            previous is not None
            and self._requests == requests
            # Hash preserves Decimal textual scale, unlike Decimal equality.
            and _input_hash(previous.source.data) == _input_hash(source.data)
            and previous.source.provenance == source.provenance
        ):
            result = AnalysisView(source, previous.indicators, assess_quality(source.data))
        else:
            result = build_view(source, requests)
        self._view = result
        self._requests = requests
        return result


@dataclass(frozen=True, slots=True)
class CacheLoad:
    state: CacheState
    source: AnalysisSource | None
    message: str


def read_cache_source(
    root: Path,
    identity: CacheIdentity,
    *,
    allow_stale: bool = False,
    max_age: timedelta = timedelta(days=1),
) -> CacheLoad:
    """Inspect one exact identity with no provider, scanning, refresh, or write path."""
    if type(allow_stale) is not bool:
        raise DataValidationError("allow_stale must be a bool")
    inspection = CachedDailyBarsService(LocalDailyBarsCache(root)).inspect(
        identity, max_age=max_age
    )
    state = inspection.state
    if inspection.error is not None:
        return CacheLoad(state, None, str(inspection.error))
    if inspection.record is None:
        return CacheLoad(state, None, "MISS：未找到精确身份的缓存；未请求网络。")
    if state is CacheState.STALE and not allow_stale:
        return CacheLoad(state, None, "STALE：缓存已过期或观测时钟超前；需明确允许旧数据。")
    record = decode_record(encode_record(inspection.record), identity)
    return CacheLoad(
        state,
        AnalysisSource(
            record.result,
            InputProvenance(record.revision, record.content_hash, record.observed_at),
            state,
            inspection.reason,
        ),
        "仅本地只读；观测时间不证明历史可得性。",
    )


def demo_source(sample: str = "wave", history: DateRange | None = None) -> AnalysisSource:
    """120 deterministic artificial observations, every two calendar days, never trading days."""
    symbols = {"wave": "000000.SH", "trend": "000000.SZ", "flat": "000000.BJ"}
    if not isinstance(sample, str) or sample not in symbols:
        raise DataValidationError("demo sample must be wave, trend or flat")
    coverage = DateRange(date(2024, 1, 1), date(2024, 8, 26))
    if history is not None and not isinstance(history, DateRange):
        raise DataValidationError("history must be DateRange or None")
    window = coverage if history is None else DateRange(history.start, history.end)
    symbol = StockSymbol.parse(symbols[sample])
    bars: list[OHLCVBar] = []
    with localcontext(indicator_context()):
        for i in range(120):
            day = coverage.start + timedelta(days=2 * i)
            if not window.start <= day <= window.end:
                continue
            # Integer cents make generation independent of floating math and random libraries.
            cents = (
                2000
                if sample == "flat"
                else (
                    1500 + 9 * i
                    if sample == "trend"
                    else 2200 + 3 * i + (10 - abs(i % 40 - 20)) * 18 + (i % 7 - 3) * 5
                )
            )
            close = Decimal(cents) / 100
            opening = close if sample == "flat" else close + Decimal((i % 5 - 2) * 7) / 100
            high = max(opening, close) + Decimal("0.17")
            low = min(opening, close) - Decimal("0.13")
            volume = 0 if i == 43 else 100000 + (i * 17231) % 200000
            # Amount is intentionally unknown, not manufactured as close * volume.
            bars.append(OHLCVBar(symbol, day, opening, high, low, close, volume, None))
    return AnalysisSource(
        DailyBarsResult(
            DailyBarsRequest(symbol, window), tuple(bars), f"synthetic-demo-{sample}-v1", True
        )
    )
