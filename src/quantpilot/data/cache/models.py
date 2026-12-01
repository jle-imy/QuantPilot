"""Pure cache identities and immutable records, independent of storage and providers."""

import hashlib
import json
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from enum import StrEnum
from re import fullmatch

from quantpilot.data.contracts import (
    Adjustment,
    DailyBarsRequest,
    DailyBarsResult,
    DateRange,
    StockSymbol,
)
from quantpilot.data.quality import revalidate_result
from quantpilot.errors import DataValidationError

SCHEMA_VERSION = 1
NORMALIZED_SCHEMA_VERSION = 1
UNITS = {"price": "CNY/share", "volume": "share", "amount": "CNY"}


def canonical_json(value: object) -> bytes:
    """Encode finite JSON with sorted keys, ASCII escapes and no insignificant whitespace."""
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    ).encode("utf-8")


def validate_utc(value: datetime, field: str = "observed_at") -> None:
    """Require an aware UTC timestamp, with no implicit local-time interpretation."""
    if not isinstance(value, datetime) or value.utcoffset() != timedelta(0):
        raise DataValidationError(f"{field} must be a timezone-aware UTC datetime")


def _identifier(value: str, field: str) -> None:
    if (
        not isinstance(value, str)
        or not value
        or len(value) > 128
        or value.strip() != value
        or any(ord(char) < 32 for char in value)
    ):
        raise DataValidationError(
            f"{field} must be a nonblank identifier of at most 128 characters"
        )


@dataclass(frozen=True, slots=True)
class CacheIdentity:
    """Exact-request identity; every field affects the deterministic safe filename."""

    request: DailyBarsRequest
    source: str
    provider_id: str
    provider_version: str
    adapter_version: str
    is_synthetic: bool
    normalized_schema_version: int = NORMALIZED_SCHEMA_VERSION
    adjustment_as_of: date | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.request, DailyBarsRequest):
            raise DataValidationError("cache request must be a DailyBarsRequest")
        request = self.request
        if not isinstance(request.symbol, StockSymbol) or not isinstance(
            request.date_range, DateRange
        ):
            raise DataValidationError("cache request contains invalid nested models")
        # Reconstruct even frozen inputs: callers can bypass dataclass validation.
        validated = DailyBarsRequest(
            StockSymbol(request.symbol.code, request.symbol.market),
            DateRange(request.date_range.start, request.date_range.end),
            request.adjustment,
        )
        object.__setattr__(self, "request", validated)
        for field in ("source", "provider_id", "provider_version", "adapter_version"):
            _identifier(getattr(self, field), field)
        if type(self.is_synthetic) is not bool:
            raise DataValidationError("cache is_synthetic must be a bool")
        if type(self.normalized_schema_version) is not int or self.normalized_schema_version < 1:
            raise DataValidationError("normalized_schema_version must be a positive integer")
        if validated.adjustment is Adjustment.NONE:
            if self.adjustment_as_of is not None:
                raise DataValidationError("NONE identity must omit adjustment_as_of")
        elif type(self.adjustment_as_of) is not date:
            raise DataValidationError(
                "adjusted cache identity must pin an explicit factor snapshot"
            )

    def as_dict(self) -> dict[str, object]:
        """Return the documented canonical identity shape; no paths contain these values."""
        return {
            "identity_version": 1,
            "source": self.source,
            "provider_id": self.provider_id,
            "provider_version": self.provider_version,
            "adapter_version": self.adapter_version,
            "normalized_schema_version": self.normalized_schema_version,
            "request": {
                "symbol": str(self.request.symbol),
                "start": self.request.date_range.start.isoformat(),
                "end": self.request.date_range.end.isoformat(),
                "adjustment": self.request.adjustment.value,
            },
            "is_synthetic": self.is_synthetic,
            "adjustment_as_of": (
                self.adjustment_as_of.isoformat() if self.adjustment_as_of is not None else None
            ),
        }

    @property
    def key(self) -> str:
        """SHA-256 of the canonical identity, safe as a single path component."""
        return hashlib.sha256(canonical_json(self.as_dict())).hexdigest()


@dataclass(frozen=True, slots=True)
class CacheRecord:
    """One validated publication; observed_at is retrieval time, not historical availability."""

    identity: CacheIdentity
    result: DailyBarsResult
    observed_at: datetime
    revision: str
    content_hash: str
    refresh_reason: str
    previous_revision: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.identity, CacheIdentity) or not isinstance(
            self.result, DailyBarsResult
        ):
            raise DataValidationError("cache record requires identity and standard result models")
        object.__setattr__(self, "identity", validate_identity(self.identity))
        object.__setattr__(self, "result", revalidate_result(self.result))
        validate_utc(self.observed_at)
        if not isinstance(self.revision, str) or fullmatch(r"[0-9a-f]{32}", self.revision) is None:
            raise DataValidationError("cache revision must be a lowercase UUID hex token")
        if (
            not isinstance(self.content_hash, str)
            or fullmatch(r"[0-9a-f]{64}", self.content_hash) is None
        ):
            raise DataValidationError("content_hash must be a lowercase SHA-256 digest")
        if self.previous_revision is not None and (
            not isinstance(self.previous_revision, str)
            or fullmatch(r"[0-9a-f]{32}", self.previous_revision) is None
        ):
            raise DataValidationError("previous_revision must be a revision token or None")
        _identifier(self.refresh_reason, "refresh_reason")
        if (
            self.result.request != self.identity.request
            or self.result.provider != self.identity.source
            or self.result.is_synthetic != self.identity.is_synthetic
            or self.result.adjustment_as_of != self.identity.adjustment_as_of
        ):
            raise DataValidationError("cache result does not match its complete source identity")


def validate_identity(identity: CacheIdentity) -> CacheIdentity:
    """Return a fresh validated identity before hashing, lookup or persistence."""
    if not isinstance(identity, CacheIdentity):
        raise DataValidationError("identity must be a CacheIdentity")
    return CacheIdentity(
        request=identity.request,
        source=identity.source,
        provider_id=identity.provider_id,
        provider_version=identity.provider_version,
        adapter_version=identity.adapter_version,
        is_synthetic=identity.is_synthetic,
        normalized_schema_version=identity.normalized_schema_version,
        adjustment_as_of=identity.adjustment_as_of,
    )


class CacheState(StrEnum):
    HIT = "hit"
    MISS = "miss"
    STALE = "stale"
    CORRUPT = "corrupt"
    INCOMPATIBLE = "incompatible"
    UNAVAILABLE = "unavailable"


class CacheMode(StrEnum):
    CACHE_ONLY = "cache-only"
    PREFER_CACHE = "prefer-cache"
    REFRESH = "refresh"
