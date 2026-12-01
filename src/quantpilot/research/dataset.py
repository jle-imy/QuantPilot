"""Pure, per-security historical features and forward observation labels."""

from decimal import DecimalException, localcontext

from quantpilot.errors import DataValidationError
from quantpilot.indicators.contracts import (
    EMAParameters,
    IndicatorName,
    IndicatorRequest,
    MACDParameters,
    MAParameters,
    RSIParameters,
)
from quantpilot.indicators.engine import calculate_many
from quantpilot.indicators.precision import indicator_context
from quantpilot.research.contracts import (
    FeatureSpec,
    LabelSpec,
    ResearchDataset,
    ResearchSample,
    ResearchSource,
    ResearchValidationError,
    canonical_json,
)

_DEFAULT_FEATURE_SPEC = FeatureSpec()
_DEFAULT_LABEL_SPEC = LabelSpec()
_NORMALIZED_COLUMNS = (
    "ma5_ratio",
    "ema12_ratio",
    "macd_dif_ratio",
    "macd_signal_ratio",
    "macd_hist_ratio",
)


def _source_samples(
    source: ResearchSource, feature_spec: FeatureSpec, label_spec: LabelSpec
) -> tuple[ResearchSample, ...]:
    ma, ema, macd, rsi = calculate_many(
        source.data,
        (
            IndicatorRequest(IndicatorName.MA, MAParameters(5)),
            IndicatorRequest(IndicatorName.EMA, EMAParameters(12)),
            IndicatorRequest(IndicatorName.MACD, MACDParameters(12, 26, 9)),
            IndicatorRequest(IndicatorName.RSI, RSIParameters(14)),
        ),
        provenance=source.provenance,
    )
    components = (
        ma.series[0].values,
        ema.series[0].values,
        macd.series[2].values,
        macd.series[3].values,
        macd.series[4].values,
    )
    samples: list[ResearchSample] = []
    bars = source.data.bars
    with localcontext(indicator_context()):
        for index, bar in enumerate(bars):
            normalized = tuple(
                None if value is None else value / bar.close - (1 if position < 2 else 0)
                for position, values in enumerate(components)
                for value in (values[index],)
            )
            features = dict(zip(_NORMALIZED_COLUMNS, normalized, strict=True))
            features["rsi14"] = rsi.series[0].values[index]
            features["return1"] = bar.close / bars[index - 1].close - 1 if index else None
            future = index + label_spec.horizon
            end = bars[future].trade_date if future < len(bars) else None
            label = bars[future].close / bar.close - 1 if end is not None else None
            samples.append(
                ResearchSample(
                    str(bar.symbol),
                    bar.trade_date,
                    tuple(features[column] for column in feature_spec.columns),
                    label,
                    end,
                    end,
                    bar.trade_date,
                )
            )
    return tuple(samples)


def build_dataset(
    sources: tuple[ResearchSource, ...],
    feature_spec: FeatureSpec = _DEFAULT_FEATURE_SPEC,
    label_spec: LabelSpec = _DEFAULT_LABEL_SPEC,
) -> ResearchDataset:
    """Deeply validate synthetic inputs, canonicalize symbols, and retain every observation."""
    if not isinstance(sources, tuple) or not 1 <= len(sources) <= 4:
        raise ResearchValidationError("sources must be a tuple of 1..4 ResearchSource values")
    if not isinstance(feature_spec, FeatureSpec) or not isinstance(label_spec, LabelSpec):
        raise ResearchValidationError("feature_spec and label_spec require their contract types")
    if any(not isinstance(source, ResearchSource) for source in sources):
        raise ResearchValidationError("sources must contain ResearchSource values")
    try:
        features = FeatureSpec(feature_spec.columns, feature_spec.version)
        labels = LabelSpec(label_spec.horizon, label_spec.version)
        checked = tuple(ResearchSource(source.data, source.provenance) for source in sources)
        ordered = tuple(sorted(checked, key=lambda source: str(source.data.request.symbol)))
        if len({str(source.data.request.symbol) for source in ordered}) != len(ordered):
            raise ResearchValidationError("duplicate source symbol")
        samples = tuple(
            sorted(
                (
                    sample
                    for source in ordered
                    for sample in _source_samples(source, features, labels)
                ),
                key=lambda sample: sample.key,
            )
        )
        return ResearchDataset(ordered, features, labels, samples)
    except (DataValidationError, DecimalException, AttributeError, TypeError, ValueError) as exc:
        raise ResearchValidationError(f"cannot build research dataset: {exc}") from exc


def audit_dataset(dataset: ResearchDataset) -> None:
    """Recompute all values and compare exact serialization, including Decimal text scale."""
    if not isinstance(dataset, ResearchDataset):
        raise ResearchValidationError("dataset must be ResearchDataset")
    try:
        expected = build_dataset(dataset.sources, dataset.feature_spec, dataset.label_spec)
        # A second structural constructor also rejects forged coverage, types and ordering.
        checked = ResearchDataset(
            dataset.sources,
            dataset.feature_spec,
            dataset.label_spec,
            dataset.samples,
            dataset.version,
        )
        if canonical_json(checked) != canonical_json(expected):
            raise ResearchValidationError("dataset does not match source-derived features/labels")
    except (DataValidationError, AttributeError, TypeError, ValueError) as exc:
        raise ResearchValidationError(f"research dataset audit failed: {exc}") from exc
