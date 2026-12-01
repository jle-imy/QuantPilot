"""Explicit cache policies composing storage, quality checks and a provider."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from quantpilot.data.cache.models import (
    CacheIdentity,
    CacheMode,
    CacheRecord,
    CacheState,
    validate_identity,
    validate_utc,
)
from quantpilot.data.cache.store import LocalDailyBarsCache
from quantpilot.data.contracts import DailyBarsProvider
from quantpilot.data.quality import (
    QualityReport,
    RevisionReport,
    assess_quality,
    compare_results,
    revalidate_result,
)
from quantpilot.errors import (
    CacheCorruptError,
    CacheError,
    CacheIncompatibleError,
    CachePolicyError,
    CacheUnavailableError,
    DataFetchError,
    DataValidationError,
)


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _validate_age(max_age: timedelta) -> None:
    if not isinstance(max_age, timedelta) or max_age < timedelta(0):
        raise DataValidationError("max_age must be a nonnegative timedelta")


def _state(record: CacheRecord, now: datetime, max_age: timedelta) -> tuple[CacheState, str | None]:
    if record.observed_at > now:
        return CacheState.STALE, "future_observation"
    if now - record.observed_at >= max_age:
        return CacheState.STALE, "max_age_reached"
    return CacheState.HIT, None


@dataclass(frozen=True, slots=True)
class CacheInspection:
    state: CacheState
    record: CacheRecord | None = None
    reason: str | None = None
    error: CacheError | None = None


@dataclass(frozen=True, slots=True)
class CacheOutcome:
    record: CacheRecord
    state: CacheState
    origin: str
    quality: QualityReport
    changes: RevisionReport | None = None
    stale_reason: str | None = None
    refresh_error: str | None = None


class CachedDailyBarsService:
    """No implicit network; integrity/storage failures never become cache misses."""

    def __init__(
        self,
        cache: LocalDailyBarsCache,
        provider: DailyBarsProvider | None = None,
        *,
        clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        self._cache = cache
        self._provider = provider
        self._clock = clock

    def inspect(
        self, identity: CacheIdentity, *, max_age: timedelta = timedelta(days=1)
    ) -> CacheInspection:
        """Read-only status inspection, preserving the cause of any storage/integrity error."""
        identity = validate_identity(identity)
        _validate_age(max_age)
        try:
            record = self._cache.read(identity)
        except CacheCorruptError as exc:
            return CacheInspection(CacheState.CORRUPT, error=exc)
        except CacheIncompatibleError as exc:
            return CacheInspection(CacheState.INCOMPATIBLE, error=exc)
        except CacheUnavailableError as exc:
            return CacheInspection(CacheState.UNAVAILABLE, error=exc)
        if record is None:
            return CacheInspection(CacheState.MISS)
        now = self._clock()
        validate_utc(now, "now")
        state, reason = _state(record, now, max_age)
        return CacheInspection(state, record, reason)

    def get(
        self,
        identity: CacheIdentity,
        *,
        mode: CacheMode = CacheMode.CACHE_ONLY,
        max_age: timedelta = timedelta(days=1),
        allow_network: bool = False,
        allow_stale: bool = False,
        stale_if_error: bool = False,
        allow_empty_refresh: bool = False,
    ) -> CacheOutcome:
        """Return validated cached/fetched data under the explicit selected policy.

        allow_network authorizes any provider call, even an injected offline one.
        Data-use rights remain the caller's responsibility; it is not a license grant.
        """
        identity = validate_identity(identity)
        if not isinstance(mode, CacheMode):
            raise DataValidationError("mode must be a CacheMode")
        for flag in (allow_network, allow_stale, stale_if_error, allow_empty_refresh):
            if type(flag) is not bool:
                raise DataValidationError("cache policy switches must be bools")
        inspection = self.inspect(identity, max_age=max_age)
        if inspection.error is not None:
            raise inspection.error
        old = inspection.record
        if mode is not CacheMode.REFRESH and old is not None:
            if inspection.state is CacheState.HIT or allow_stale:
                return CacheOutcome(
                    old,
                    inspection.state,
                    "cache",
                    assess_quality(old.result),
                    stale_reason=inspection.reason,
                )
        if mode is CacheMode.CACHE_ONLY:
            raise CachePolicyError(
                f"cache-only cannot use {inspection.state.value} without permission"
            )
        if not allow_network:
            raise CachePolicyError("provider access requires explicit allow_network=True")
        if self._provider is None:
            raise CachePolicyError("a provider is required for an authorized update")
        if inspection.reason == "future_observation":
            raise CachePolicyError("clock precedes cached observation; refusing to overwrite it")
        try:
            result = revalidate_result(self._provider.fetch_daily(identity.request))
        except DataFetchError as exc:
            if stale_if_error and old is not None:
                # Storage/data integrity errors deliberately cannot take this fallback path.
                fallback_now = self._clock()
                validate_utc(fallback_now, "now")
                fallback_state, fallback_reason = _state(old, fallback_now, max_age)
                return CacheOutcome(
                    old,
                    fallback_state,
                    "cache",
                    assess_quality(old.result),
                    stale_reason=fallback_reason,
                    refresh_error=type(exc).__name__,
                )
            raise
        if (
            result.request != identity.request
            or result.provider != identity.source
            or result.is_synthetic != identity.is_synthetic
            or result.adjustment_as_of != identity.adjustment_as_of
        ):
            raise DataValidationError("provider result does not match the requested cache identity")
        if old is not None and old.result.bars and not result.bars and not allow_empty_refresh:
            raise CachePolicyError(
                "refusing to replace nonempty cache with empty data without opt-in"
            )
        observed_at = self._clock()
        validate_utc(observed_at)
        if old is not None and observed_at < old.observed_at:
            raise CachePolicyError("clock moved backwards during update; old cache preserved")
        changes = compare_results(old.result, result) if old is not None else None
        record = self._cache.write(
            identity,
            result,
            observed_at,
            refresh_reason=mode.value,
            expected_revision=old.revision if old is not None else None,
        )
        state, reason = _state(record, observed_at, max_age)
        return CacheOutcome(
            record, state, "provider", assess_quality(result), changes, stale_reason=reason
        )
