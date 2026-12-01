"""Read-only application bridge from validated cache records to the pure indicator engine."""

from quantpilot.data.cache.codec import decode_record, encode_record
from quantpilot.data.cache.models import CacheRecord
from quantpilot.errors import IndicatorValidationError
from quantpilot.indicators.contracts import IndicatorRequest, IndicatorResult, InputProvenance
from quantpilot.indicators.engine import calculate_many


def calculate_cached(
    record: CacheRecord, requests: tuple[IndicatorRequest, ...]
) -> tuple[IndicatorResult, ...]:
    """Recheck the record hash and contract, then copy available source provenance.

    No files are read or written here; the caller separately selects/reads a cache record.
    Cache integrity errors remain cache errors and are never hidden as indicator results.
    """
    if not isinstance(record, CacheRecord):
        raise IndicatorValidationError("record must be a validated CacheRecord")
    checked = decode_record(encode_record(record), record.identity)
    return calculate_many(
        checked.result,
        requests,
        provenance=InputProvenance(checked.revision, checked.content_hash, checked.observed_at),
    )
