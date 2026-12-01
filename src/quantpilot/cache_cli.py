"""CLI formatting for the shared cache service; all policy lives in the service."""

import argparse
import json
from dataclasses import asdict
from datetime import date, timedelta
from math import isfinite
from pathlib import Path

from quantpilot.config import load_config
from quantpilot.data.cache.bindings import akshare_identity, synthetic_identity
from quantpilot.data.cache.models import CacheMode, CacheState
from quantpilot.data.cache.service import CachedDailyBarsService
from quantpilot.data.cache.store import LocalDailyBarsCache
from quantpilot.data.contracts import DailyBarsProvider, DailyBarsRequest
from quantpilot.data.serialization import daily_result_as_dict


def age_argument(value: str) -> timedelta:
    """Parse a finite nonnegative freshness interval in seconds."""
    try:
        seconds = float(value)
        if not isfinite(seconds) or seconds < 0:
            raise ValueError("invalid seconds")
        return timedelta(seconds=seconds)
    except (ValueError, OverflowError) as exc:
        raise argparse.ArgumentTypeError("max age must be finite nonnegative seconds") from exc


def _date_json(value: object) -> str:
    if isinstance(value, date):
        return value.isoformat()
    raise TypeError("unexpected non-JSON output value")


def run_cache_command(args: argparse.Namespace, request: DailyBarsRequest) -> int:
    """Inspect or use a cache through the same API used by Python callers."""
    config = load_config(args.config)
    root = Path(args.cache_dir) if args.cache_dir is not None else config.cache_dir
    identity = (
        synthetic_identity(request) if args.provider == "synthetic" else akshare_identity(request)
    )
    provider: DailyBarsProvider | None = None
    # Instantiate only for an explicitly permitted update. Imports do not access the network.
    if args.command == "cache-daily" and args.allow_provider and args.mode != "cache-only":
        if args.provider == "synthetic":
            from quantpilot.data.synthetic import SyntheticDailyBarsProvider

            provider = SyntheticDailyBarsProvider()
        else:
            from quantpilot.data.providers.akshare import AkshareDailyBarsProvider

            provider = AkshareDailyBarsProvider()
    service = CachedDailyBarsService(LocalDailyBarsCache(root), provider)
    if args.command == "cache-status":
        inspection = service.inspect(identity, max_age=args.max_age_seconds)
        record = inspection.record
        payload = {
            "state": inspection.state.value,
            "cache_key": identity.key,
            "identity": identity.as_dict(),
            "observed_at": record.observed_at.isoformat() if record else None,
            "revision": record.revision if record else None,
            "stale_reason": inspection.reason,
            "error": type(inspection.error).__name__ if inspection.error else None,
        }
        print(json.dumps(payload, ensure_ascii=True, indent=2))
        if inspection.state is CacheState.HIT:
            return 0
        return 4 if inspection.state in (CacheState.MISS, CacheState.STALE) else 5
    outcome = service.get(
        identity,
        mode=CacheMode(args.mode),
        max_age=args.max_age_seconds,
        allow_network=args.allow_provider,
        allow_stale=args.allow_stale,
        stale_if_error=args.stale_if_error,
        allow_empty_refresh=args.allow_empty_refresh,
    )
    payload = {
        "cache": {
            "state": outcome.state.value,
            "origin": outcome.origin,
            "cache_key": outcome.record.identity.key,
            "revision": outcome.record.revision,
            "previous_revision": outcome.record.previous_revision,
            "observed_at": outcome.record.observed_at.isoformat(),
            "refresh_error": outcome.refresh_error,
            "stale_reason": outcome.stale_reason,
        },
        "data": daily_result_as_dict(outcome.record.result),
        "quality": asdict(outcome.quality),
        "changes": asdict(outcome.changes) if outcome.changes is not None else None,
    }
    print(json.dumps(payload, ensure_ascii=True, indent=2, default=_date_json))
    return 0
