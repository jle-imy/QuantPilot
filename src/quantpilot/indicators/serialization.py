"""Explicit JSON-ready indicator output, keeping Decimal, dates and unknowns distinct."""

from dataclasses import asdict

from quantpilot.errors import IndicatorValidationError
from quantpilot.indicators.contracts import IndicatorResult


def indicator_result_as_dict(result: IndicatorResult) -> dict[str, object]:
    """Revalidate an output before serializing; never turn undefined values into zero."""
    if not isinstance(result, IndicatorResult):
        raise IndicatorValidationError("result must be an IndicatorResult")
    checked = IndicatorResult(result.request, result.input_metadata, result.dates, result.series)
    request = checked.request
    metadata = checked.input_metadata
    source_request = metadata.data_request
    provenance = metadata.provenance
    return {
        "schema": "quantpilot.indicator-result.v1",
        "request": {
            "name": request.name.value,
            "parameters": asdict(request.parameters),
            "price_field": request.price_field.value,
            "calculation_version": request.calculation_version,
            "precision_policy": request.precision_policy,
        },
        "input_metadata": {
            "symbol": str(source_request.symbol),
            "start": source_request.date_range.start.isoformat(),
            "end": source_request.date_range.end.isoformat(),
            "adjustment": source_request.adjustment.value,
            "adjustment_as_of": metadata.adjustment_as_of.isoformat()
            if metadata.adjustment_as_of is not None
            else None,
            "provider": metadata.provider,
            "is_synthetic": metadata.is_synthetic,
            "input_hash": metadata.input_hash,
            "input_hash_schema": metadata.input_hash_schema,
            "revision": provenance.revision,
            "source_content_hash": provenance.source_content_hash,
            "observed_at": provenance.observed_at.isoformat()
            if provenance.observed_at is not None
            else None,
            "historical_availability": "unknown",
        },
        "dates": [day.isoformat() for day in checked.dates],
        "series": [
            {
                "name": component.name,
                "values": [str(value) if value is not None else None for value in component.values],
                "defined": [value is not None for value in component.values],
                "warmup_count": component.warmup_count,
            }
            for component in checked.series
        ],
    }
