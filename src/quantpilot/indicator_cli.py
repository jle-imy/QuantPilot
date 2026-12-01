"""Offline indicator CLI: explicitly synthetic data or read-only exact-request cache."""

import argparse
import json
from datetime import timedelta
from pathlib import Path

from quantpilot.config import load_config
from quantpilot.data.cache.bindings import akshare_identity, synthetic_identity
from quantpilot.data.cache.service import CachedDailyBarsService
from quantpilot.data.cache.store import LocalDailyBarsCache
from quantpilot.data.contracts import DailyBarsRequest
from quantpilot.data.synthetic import SyntheticDailyBarsProvider
from quantpilot.errors import IndicatorValidationError
from quantpilot.indicator_service import calculate_cached
from quantpilot.indicators.contracts import (
    EMAParameters,
    EMASeed,
    IndicatorName,
    IndicatorRequest,
    MACDParameters,
    MAParameters,
    PriceField,
    RSIParameters,
)
from quantpilot.indicators.engine import calculate_many
from quantpilot.indicators.serialization import indicator_result_as_dict


def _requests(args: argparse.Namespace) -> tuple[IndicatorRequest, ...]:
    names = tuple(IndicatorName) if args.indicator == "all" else (IndicatorName(args.indicator),)
    options = {
        IndicatorName.MA: {"window"},
        IndicatorName.EMA: {"span", "seed"},
        IndicatorName.MACD: {"fast", "slow", "signal", "seed"},
        IndicatorName.RSI: {"period"},
    }
    allowed = set().union(*(options[name] for name in names))
    for option in ("window", "span", "fast", "slow", "signal", "seed", "period"):
        if getattr(args, option) is not None and option not in allowed:
            raise IndicatorValidationError(f"--{option} does not apply to the selected indicator")
    field = PriceField(args.price_field)
    seed = EMASeed(args.seed) if args.seed is not None else EMASeed.FIRST
    requests: list[IndicatorRequest] = []
    for name in names:
        if name is IndicatorName.MA:
            parameters = MAParameters(args.window if args.window is not None else 5)
            requests.append(IndicatorRequest(name, parameters, field))
        elif name is IndicatorName.EMA:
            requests.append(
                IndicatorRequest(
                    name, EMAParameters(args.span if args.span is not None else 12, seed), field
                )
            )
        elif name is IndicatorName.MACD:
            requests.append(
                IndicatorRequest(
                    name,
                    MACDParameters(
                        args.fast if args.fast is not None else 12,
                        args.slow if args.slow is not None else 26,
                        args.signal if args.signal is not None else 9,
                        seed,
                    ),
                    field,
                )
            )
        else:
            requests.append(
                IndicatorRequest(
                    name, RSIParameters(args.period if args.period is not None else 14), field
                )
            )
    return tuple(requests)


def run_indicator_command(args: argparse.Namespace, data_request: DailyBarsRequest) -> int:
    """Calculate without fetching real data, refreshing caches or persisting indicators."""
    requests = _requests(args)
    source: dict[str, object]
    if args.source == "synthetic":
        if (
            any(
                getattr(args, option) is not None
                for option in ("cache_provider", "cache_dir", "config", "max_age_seconds")
            )
            or args.allow_stale
        ):
            raise IndicatorValidationError("cache options require --source cache")
        results = calculate_many(SyntheticDailyBarsProvider().fetch_daily(data_request), requests)
        source = {"origin": "synthetic", "cache_state": None, "stale_reason": None}
    else:
        if args.cache_provider is None:
            raise IndicatorValidationError("--source cache requires explicit --cache-provider")
        config = load_config(args.config)
        root = Path(args.cache_dir) if args.cache_dir is not None else config.cache_dir
        identity = (
            synthetic_identity(data_request)
            if args.cache_provider == "synthetic"
            else akshare_identity(data_request)
        )
        service = CachedDailyBarsService(LocalDailyBarsCache(root))
        outcome = service.get(
            identity,
            max_age=args.max_age_seconds if args.max_age_seconds is not None else timedelta(days=1),
            allow_stale=args.allow_stale,
        )
        results = calculate_cached(outcome.record, requests)
        source = {
            "origin": "cache",
            "cache_state": outcome.state.value,
            "stale_reason": outcome.stale_reason,
        }
    print(
        json.dumps(
            {
                "schema": "quantpilot.indicators.v1",
                "source": source,
                "results": [indicator_result_as_dict(result) for result in results],
            },
            ensure_ascii=True,
            indent=2,
            allow_nan=False,
        )
    )
    return 0
