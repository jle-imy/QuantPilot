"""Explicit identities for the two existing providers, without importing market libraries."""

from quantpilot.data.cache.models import CacheIdentity
from quantpilot.data.contracts import DailyBarsRequest


def akshare_identity(request: DailyBarsRequest) -> CacheIdentity:
    """Bind M1's pinned dependency and adapter semantics; no network or dependency import."""
    return CacheIdentity(request, "akshare-eastmoney", "akshare", "1.20.37", "1", False)


def synthetic_identity(request: DailyBarsRequest) -> CacheIdentity:
    """Bind the existing fixed artificial fixture independently of real market identities."""
    return CacheIdentity(request, "synthetic-fixture", "synthetic", "1", "1", True)
