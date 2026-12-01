"""Frozen causal structural fixtures: latent information precedes its artificial price effect."""

import random
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal, localcontext

from quantpilot.data.contracts import (
    DailyBarsRequest,
    DailyBarsResult,
    DateRange,
    OHLCVBar,
    StockSymbol,
)
from quantpilot.fusion.contracts import FusionDataset, FusionError
from quantpilot.fusion.dataset import build_fusion_dataset
from quantpilot.indicators.precision import indicator_context
from quantpilot.information.clock import SyntheticInformationClock
from quantpilot.information.contracts import (
    EventKind,
    InformationEvent,
    MappingStatus,
    SourceSpec,
    SymbolMapping,
    text_hash,
)
from quantpilot.information.store import InformationStore
from quantpilot.research.contracts import LabelSpec, ResearchSource
from quantpilot.research.dataset import build_dataset

SCENARIOS = (
    "noise",
    "informative",
    "delayed",
    "revision",
    "withdrawal",
    "conflict",
    "multi",
    "sparse",
    "bait",
    "regime",
)
GENERATOR_VERSION = "synthetic-fusion-process-v1"


def synthetic_inputs(
    scenario: str = "noise",
    *,
    observations: int = 360,
    seed: int = 20261114,
) -> tuple[tuple[ResearchSource, ...], InformationStore]:
    if type(scenario) is not str or scenario not in SCENARIOS:
        raise FusionError("unknown fusion synthetic scenario")
    if type(observations) is not int or not 40 <= observations <= 500:
        raise FusionError("fusion observations must be 40..500")
    if type(seed) is not int or not 0 <= seed <= 2147483647:
        raise FusionError("fusion seed requires bounded nonnegative integer")
    sources = []
    events: list[InformationEvent] = []
    clock = SyntheticInformationClock()
    for symbol_index in range(2 if scenario == "multi" else 1):
        symbol = StockSymbol.parse(("000000.SH", "000000.SZ")[symbol_index])
        signals = random.Random(seed + symbol_index * 101)
        noise = random.Random(seed + 10000 + symbol_index * 101)
        bars = []
        close, previous_signal = Decimal(100), 0
        for slot in range(observations):
            if symbol_index and slot % 7 == 6:
                continue
            day = date(2020, 1, 1) + timedelta(days=slot * 2)
            signal = signals.choice((-1, 1))
            with localcontext(indicator_context()):
                loading = Decimal(0) if scenario == "noise" else Decimal("0.005")
                if scenario == "regime" and slot >= 240:
                    loading = -loading
                change = loading * previous_signal + Decimal(noise.randrange(-10, 11)) / 10000
                opening = close
                close = +(opening * (1 + change))
                bars.append(
                    OHLCVBar(
                        symbol,
                        day,
                        opening,
                        max(opening, close) * Decimal("1.001"),
                        min(opening, close) * Decimal("0.999"),
                        close,
                        100000,
                    )
                )
            previous_signal = signal
            if scenario == "sparse" and slot % 10:
                continue
            at = clock.on_date(day)
            received = at - timedelta(hours=1)
            if scenario in ("delayed", "bait"):
                received = at + timedelta(days=1, hours=1)
            token = "SYN_POS" if signal > 0 else "SYN_NEG"
            body: str | None = token
            if scenario == "revision":
                body = "SYN_NEG" if signal > 0 else "SYN_POS"
            if scenario == "sparse" and slot % 30:
                body = None if slot % 30 == 10 else "synthetic unknown"
            mapping = (SymbolMapping(MappingStatus.EXPLICIT, (str(symbol),), received),)
            record = f"s{symbol_index}-t{slot}"
            original = InformationEvent(
                record + "-v1",
                1,
                "origin",
                record,
                1,
                received,
                body,
                text_hash(body),
                published_at=at - timedelta(hours=2),
                mappings=mapping,
                topic_id=record,
            )
            events.append(original)
            if scenario == "revision":
                events.append(
                    replace(
                        original,
                        event_id=record + "-v2",
                        content_version=2,
                        previous_version=1,
                        received_at=at + timedelta(hours=1),
                        revised_at=at + timedelta(minutes=30),
                        content=token,
                        content_hash=text_hash(token),
                    )
                )
            elif scenario == "withdrawal":
                events.append(
                    replace(
                        original,
                        event_id=record + "-v2",
                        content_version=2,
                        previous_version=1,
                        received_at=at - timedelta(minutes=30),
                        kind=EventKind.WITHDRAWAL,
                        content=None,
                        content_hash=None,
                        withdrawn_at=at - timedelta(minutes=35),
                    )
                )
            elif scenario == "conflict":
                opposite = "SYN_NEG" if signal > 0 else "SYN_POS"
                events.append(
                    replace(
                        original,
                        event_id=record + "-other",
                        source_id="other",
                        received_at=received + timedelta(minutes=1),
                        content=opposite,
                        content_hash=text_hash(opposite),
                    )
                )
        request = DailyBarsRequest(symbol, DateRange(bars[0].trade_date, bars[-1].trade_date))
        sources.append(
            ResearchSource(
                DailyBarsResult(
                    request,
                    tuple(bars),
                    f"{GENERATOR_VERSION}-{scenario}-{seed}-{symbol_index}",
                    True,
                )
            )
        )
    ordered = sorted(events, key=lambda e: (e.received_at, e.event_id))
    store = InformationStore(
        (
            SourceSpec("origin", "Synthetic latent process"),
            SourceSpec("other", "Synthetic opposing source"),
        ),
        tuple(replace(event, receipt_sequence=i + 1) for i, event in enumerate(ordered)),
    )
    return tuple(sources), store


def synthetic_dataset(
    scenario: str = "noise",
    *,
    observations: int = 360,
    seed: int = 20261114,
    horizon: int = 1,
) -> FusionDataset:
    sources, store = synthetic_inputs(scenario, observations=observations, seed=seed)
    return build_fusion_dataset(build_dataset(sources, label_spec=LabelSpec(horizon)), store)
