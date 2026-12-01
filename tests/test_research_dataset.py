"""Independent arithmetic and adversarial source-derived dataset checks."""

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_DOWN, Decimal, Inexact, localcontext

import pytest

from quantpilot.data.contracts import (
    Adjustment,
    DailyBarsRequest,
    DailyBarsResult,
    DateRange,
    OHLCVBar,
    StockSymbol,
)
from quantpilot.errors import DataValidationError
from quantpilot.indicators.contracts import InputProvenance
from quantpilot.research.contracts import (
    FeatureSpec,
    LabelSpec,
    ResearchSource,
    ResearchValidationError,
    canonical_json,
)
from quantpilot.research.dataset import audit_dataset, build_dataset


def source(
    count: int = 40,
    *,
    symbol: str = "600000.SH",
    gap: int = 1,
    offset: int = 0,
    prices: tuple[Decimal, ...] | None = None,
) -> ResearchSource:
    """Explicit synthetic observations, with gaps and nonmatching security histories."""
    stock = StockSymbol.parse(symbol)
    values = prices if prices is not None else tuple(Decimal(10 + i) for i in range(count))
    start = date(2024, 1, 1) + timedelta(days=offset)
    bars = tuple(
        OHLCVBar(stock, start + timedelta(days=i * gap), p, p, p, p, 0)
        for i, p in enumerate(values)
    )
    return ResearchSource(
        DailyBarsResult(
            DailyBarsRequest(stock, DateRange(start, bars[-1].trade_date)),
            bars,
            "dataset-test-synthetic",
            True,
        )
    )


@pytest.mark.parametrize("horizon", [1, 5, 10])
def test_forward_label_independent_observation_oracle(horizon: int) -> None:
    data = build_dataset((source(gap=3),), label_spec=LabelSpec(horizon))
    with localcontext() as ctx:
        ctx.prec = 34
        for index, row in enumerate(data.samples):
            if index + horizon >= 40:
                assert row.label is row.label_end is row.label_available_at is None
            else:
                assert row.label == Decimal(10 + index + horizon) / Decimal(10 + index) - 1
                assert row.label_end == date(2024, 1, 1) + timedelta(days=3 * (index + horizon))
                assert row.label_available_at == row.label_end
    audit_dataset(data)


def test_closed_features_independent_values_and_missing_mask() -> None:
    data = build_dataset((source(prices=(Decimal(10),) * 30),))
    first, fifth, fifteenth = data.samples[0], data.samples[4], data.samples[14]
    assert first.feature_values == (
        None,
        Decimal(0),
        Decimal(0),
        Decimal(0),
        Decimal(0),
        None,
        None,
    )
    assert first.feature_defined_mask == (False, True, True, True, True, False, False)
    assert fifth.feature_values == (Decimal(0),) * 5 + (None, Decimal(0))
    assert fifteenth.feature_values == (Decimal(0),) * 5 + (Decimal(50), Decimal(0))
    rising = build_dataset((source(),), FeatureSpec(("ma5_ratio", "return1")))
    with localcontext() as ctx:
        ctx.prec = 34
        assert rising.samples[4].feature_values == (Decimal(12) / 14 - 1, Decimal(14) / 13 - 1)


def test_future_append_and_price_perturbation_preserve_past_features() -> None:
    original = source(30)
    extended = source(40)
    revised_prices = tuple(Decimal(10 + i) if i < 25 else Decimal(200 + i) for i in range(40))
    before = build_dataset((original,))
    after = build_dataset((extended,))
    revised = build_dataset((source(prices=revised_prices),))
    assert [s.feature_values for s in before.samples] == [
        s.feature_values for s in after.samples[:30]
    ]
    assert before.samples[:25] == after.samples[:25]
    assert before.samples[:20] == revised.samples[:20]
    assert before.samples[20].feature_values == revised.samples[20].feature_values
    assert before.samples[20].label != revised.samples[20].label
    assert before.dataset_hash != after.dataset_hash != revised.dataset_hash


def test_multisymbol_alignment_and_canonical_source_order() -> None:
    a = source(25, symbol="600000.SH", gap=2)
    b = source(19, symbol="000001.SZ", offset=1, gap=3)
    data = build_dataset((a, b), FeatureSpec(("return1",)), LabelSpec(5))
    assert [str(s.data.request.symbol) for s in data.sources] == ["000001.SZ", "600000.SH"]
    assert len(data.samples) == 44
    assert [r.key for r in data.samples] == sorted(r.key for r in data.samples)
    for original in (a, b):
        rows = tuple(r for r in data.samples if r.symbol == str(original.data.request.symbol))
        assert tuple(r.feature_date for r in rows) == tuple(
            b.trade_date for b in original.data.bars
        )
        assert rows[0].label_end == original.data.bars[5].trade_date
    assert (
        data.dataset_hash
        == build_dataset((b, a), FeatureSpec(("return1",)), LabelSpec(5)).dataset_hash
    )
    with pytest.raises(ResearchValidationError):
        build_dataset((a, a))


def test_identity_preserves_provenance_and_decimal_text() -> None:
    a = source(prices=(Decimal("10.0"),) * 25)
    b = source(prices=(Decimal("10.00"),) * 25)
    provenance = InputProvenance("rev-2", "a" * 64, datetime(2024, 1, 1, tzinfo=UTC))
    data = build_dataset((a,))
    revised = build_dataset((replace(a, provenance=provenance),))
    assert data.dataset_hash != build_dataset((b,)).dataset_hash
    assert data.dataset_hash != revised.dataset_hash
    assert revised.sources[0].provenance == provenance
    assert revised.manifest["historical_availability"] == "unknown"
    assert revised.manifest["is_synthetic"] is True


def test_ambient_decimal_context_and_input_immutability() -> None:
    original = source()
    text = canonical_json(original)
    expected = canonical_json(build_dataset((original,)))
    with localcontext() as ctx:
        ctx.prec = 3
        ctx.rounding = ROUND_DOWN
        ctx.traps[Inexact] = True
        flags = ctx.flags.copy()
        assert canonical_json(build_dataset((original,))) == expected
        assert ctx.prec == 3 and ctx.rounding == ROUND_DOWN
        assert ctx.flags.copy() == flags, {
            str(signal): (flags[signal], ctx.flags[signal])
            for signal in flags
            if flags[signal] != ctx.flags[signal]
        }
    assert canonical_json(original) == text


@pytest.mark.parametrize("field", ["feature_values", "label", "label_end", "samples", "version"])
def test_dataset_audit_rejects_forged_payload(field: str) -> None:
    data = build_dataset((source(),))
    if field == "samples":
        object.__setattr__(data, "samples", tuple(reversed(data.samples)))
    elif field == "version":
        object.__setattr__(data, "version", "forged")
    else:
        sample = data.samples[20]
        value = {
            "feature_values": (Decimal(123),) * 7,
            "label": Decimal(123),
            "label_end": date(2024, 2, 1),
        }[field]
        object.__setattr__(sample, field, value)
    with pytest.raises(ResearchValidationError):
        audit_dataset(data)


def test_audit_compares_decimal_text_and_deep_source_contract() -> None:
    data = build_dataset((source(),))
    row = data.samples[0]
    object.__setattr__(row, "feature_values", (None, Decimal("0.00"), *row.feature_values[2:]))
    with pytest.raises(ResearchValidationError):
        audit_dataset(data)
    data = build_dataset((source(),))
    object.__setattr__(data.sources[0].data.bars[0], "close", Decimal(-1))
    with pytest.raises(ResearchValidationError):
        audit_dataset(data)


@pytest.mark.parametrize("kind", ["shuffle", "duplicate", "real", "adjusted", "bad_nested"])
def test_source_revalidation_rejects_invalid_payload(kind: str) -> None:
    value = source()
    if kind == "shuffle":
        object.__setattr__(value.data, "bars", tuple(reversed(value.data.bars)))
    elif kind == "duplicate":
        object.__setattr__(value.data, "bars", (value.data.bars[0],) * 2)
    elif kind == "real":
        object.__setattr__(value.data, "is_synthetic", False)
    elif kind == "adjusted":
        object.__setattr__(value.data.request, "adjustment", Adjustment.QFQ)
    else:
        object.__setattr__(value.data, "request", object())
    with pytest.raises(ResearchValidationError):
        build_dataset((value,))


@pytest.mark.parametrize("bad", [None, [], (), (object(),), (None,)])
def test_dataset_bad_boundaries(bad: object) -> None:
    with pytest.raises(ResearchValidationError):
        build_dataset(bad)  # type: ignore[arg-type]
    with pytest.raises(ResearchValidationError):
        audit_dataset(bad)  # type: ignore[arg-type]


def test_closed_feature_contract_blocks_external_and_label_features() -> None:
    for columns in (("future_label",), ("return1", "return1"), (), ["rsi14"]):
        with pytest.raises(DataValidationError):
            FeatureSpec(columns)  # type: ignore[arg-type]
    for horizon in (0, 101, True, 1.5):
        with pytest.raises(DataValidationError):
            LabelSpec(horizon)  # type: ignore[arg-type]
