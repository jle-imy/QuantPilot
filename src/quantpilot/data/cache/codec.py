"""Strict versioned JSON codec; no filesystem or provider access."""

import hashlib
import json
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import cast
from uuid import uuid4

from quantpilot.data.cache.models import (
    NORMALIZED_SCHEMA_VERSION,
    SCHEMA_VERSION,
    UNITS,
    CacheIdentity,
    CacheRecord,
    canonical_json,
    validate_identity,
)
from quantpilot.data.contracts import (
    Adjustment,
    DailyBarsRequest,
    DailyBarsResult,
    DateRange,
    OHLCVBar,
    StockSymbol,
)
from quantpilot.data.quality import revalidate_result
from quantpilot.errors import CacheCorruptError, CacheIncompatibleError, DataValidationError

MAX_RECORD_BYTES = 32 * 1024 * 1024


def _supported(identity: CacheIdentity) -> CacheIdentity:
    checked = validate_identity(identity)
    if checked.normalized_schema_version != NORMALIZED_SCHEMA_VERSION:
        raise CacheIncompatibleError("unsupported normalized schema version")
    return checked


def _payload(record: CacheRecord) -> dict[str, object]:
    bars = record.result.bars
    return {
        "schema_version": SCHEMA_VERSION,
        "identity": record.identity.as_dict(),
        "cache_key": record.identity.key,
        "observed_at": record.observed_at.strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
        "revision": record.revision,
        "previous_revision": record.previous_revision,
        "refresh_reason": record.refresh_reason,
        "row_count": len(bars),
        "actual_first_date": bars[0].trade_date.isoformat() if bars else None,
        "actual_last_date": bars[-1].trade_date.isoformat() if bars else None,
        "units": dict(UNITS),
        "bars": [
            {
                "symbol": str(bar.symbol),
                "date": bar.trade_date.isoformat(),
                "open": str(bar.open),
                "high": str(bar.high),
                "low": str(bar.low),
                "close": str(bar.close),
                "volume": bar.volume,
                "amount": str(bar.amount) if bar.amount is not None else None,
            }
            for bar in bars
        ],
    }


def _checked_record(record: CacheRecord) -> CacheRecord:
    if not isinstance(record, CacheRecord):
        raise DataValidationError("record must be a CacheRecord")
    return CacheRecord(
        _supported(record.identity),
        revalidate_result(record.result),
        record.observed_at,
        record.revision,
        record.content_hash,
        record.refresh_reason,
        record.previous_revision,
    )


def make_record(
    identity: CacheIdentity,
    result: DailyBarsResult,
    observed_at: datetime,
    *,
    refresh_reason: str,
    previous_revision: str | None = None,
) -> CacheRecord:
    """Create a distinct publication and hash all semantic metadata and bars."""
    provisional = CacheRecord(
        _supported(identity),
        revalidate_result(result),
        observed_at,
        uuid4().hex,
        "0" * 64,
        refresh_reason,
        previous_revision,
    )
    digest = hashlib.sha256(canonical_json(_payload(provisional))).hexdigest()
    return CacheRecord(
        provisional.identity,
        provisional.result,
        observed_at,
        provisional.revision,
        digest,
        refresh_reason,
        previous_revision,
    )


def encode_record(record: CacheRecord) -> bytes:
    """Validate and encode an existing record without changing its revision."""
    checked = _checked_record(record)
    payload = _payload(checked)
    if hashlib.sha256(canonical_json(payload)).hexdigest() != checked.content_hash:
        raise CacheCorruptError("record content hash mismatch")
    payload["content_hash"] = checked.content_hash
    encoded = canonical_json(payload)
    if len(encoded) > MAX_RECORD_BYTES:
        raise CacheCorruptError("cache record exceeds 32 MiB limit")
    return encoded


def _object(value: object, fields: set[str]) -> dict[str, object]:
    if not isinstance(value, dict) or set(value) != fields:
        raise ValueError("unexpected object fields")
    return cast(dict[str, object], value)


def _string(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("expected string")
    return value


def _day(value: object) -> date:
    text = _string(value)
    parsed = date.fromisoformat(text)
    if parsed.isoformat() != text:
        raise ValueError("date must use canonical ISO form")
    return parsed


def _decimal(value: object) -> Decimal:
    text = _string(value)
    parsed = Decimal(text)
    if not parsed.is_finite() or str(parsed) != text:
        raise ValueError("Decimal must use finite canonical text")
    return parsed


def _pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _constant(value: str) -> object:
    raise ValueError(f"nonfinite JSON number: {value}")


def decode_record(data: bytes, expected_identity: CacheIdentity) -> CacheRecord:
    """Decode strict UTF-8 JSON and rebuild every immutable domain model."""
    expected = _supported(expected_identity)
    if not isinstance(data, bytes):
        raise DataValidationError("cache input must be bytes")
    try:
        if len(data) > MAX_RECORD_BYTES or data.startswith(b"\xef\xbb\xbf"):
            raise ValueError("oversize cache or UTF-8 BOM")
        raw: object = json.loads(
            data.decode("utf-8"), object_pairs_hook=_pairs, parse_constant=_constant
        )
        if not isinstance(raw, dict) or type(raw.get("schema_version")) is not int:
            raise ValueError("schema version must be integer")
        if raw["schema_version"] != SCHEMA_VERSION:
            raise CacheIncompatibleError("unsupported cache schema version")
        envelope = _object(
            raw,
            {
                "schema_version",
                "identity",
                "cache_key",
                "observed_at",
                "revision",
                "previous_revision",
                "refresh_reason",
                "row_count",
                "actual_first_date",
                "actual_last_date",
                "units",
                "bars",
                "content_hash",
            },
        )
        identity_value = envelope["identity"]
        if (
            not isinstance(identity_value, dict)
            or type(identity_value.get("identity_version")) is not int
        ):
            raise ValueError("identity version must be integer")
        if identity_value["identity_version"] != 1:
            raise CacheIncompatibleError("unsupported identity version")
        normalized = identity_value.get("normalized_schema_version")
        if type(normalized) is not int:
            raise ValueError("normalized version must be integer")
        if normalized != NORMALIZED_SCHEMA_VERSION:
            raise CacheIncompatibleError("unsupported normalized schema version")
        identity_raw = _object(identity_value, set(expected.as_dict()))
        request_raw = _object(identity_raw["request"], {"symbol", "start", "end", "adjustment"})
        synthetic = identity_raw["is_synthetic"]
        if type(synthetic) is not bool:
            raise ValueError("synthetic flag must be bool")
        snapshot = identity_raw["adjustment_as_of"]
        identity = CacheIdentity(
            DailyBarsRequest(
                StockSymbol.parse(_string(request_raw["symbol"])),
                DateRange(_day(request_raw["start"]), _day(request_raw["end"])),
                Adjustment(_string(request_raw["adjustment"])),
            ),
            _string(identity_raw["source"]),
            _string(identity_raw["provider_id"]),
            _string(identity_raw["provider_version"]),
            _string(identity_raw["adapter_version"]),
            synthetic,
            normalized,
            _day(snapshot) if snapshot is not None else None,
        )
        if identity != expected or envelope["cache_key"] != expected.key:
            raise ValueError("cache identity does not match lookup")
        if envelope["units"] != UNITS:
            raise ValueError("cache units mismatch")
        bars_raw = envelope["bars"]
        if not isinstance(bars_raw, list):
            raise ValueError("bars must be array")
        bars: list[OHLCVBar] = []
        for raw_bar in bars_raw:
            bar = _object(
                raw_bar, {"symbol", "date", "open", "high", "low", "close", "volume", "amount"}
            )
            volume = bar["volume"]
            if type(volume) is not int:
                raise ValueError("volume must be integer")
            amount = bar["amount"]
            bars.append(
                OHLCVBar(
                    StockSymbol.parse(_string(bar["symbol"])),
                    _day(bar["date"]),
                    _decimal(bar["open"]),
                    _decimal(bar["high"]),
                    _decimal(bar["low"]),
                    _decimal(bar["close"]),
                    volume,
                    _decimal(amount) if amount is not None else None,
                )
            )
        observed_text = _string(envelope["observed_at"])
        observed = datetime.strptime(observed_text, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=UTC)
        if observed.strftime("%Y-%m-%dT%H:%M:%S.%fZ") != observed_text:
            raise ValueError("observed_at must use strict UTC form")
        previous = envelope["previous_revision"]
        record = CacheRecord(
            identity,
            DailyBarsResult(
                identity.request,
                tuple(bars),
                identity.source,
                identity.is_synthetic,
                identity.adjustment_as_of,
            ),
            observed,
            _string(envelope["revision"]),
            _string(envelope["content_hash"]),
            _string(envelope["refresh_reason"]),
            _string(previous) if previous is not None else None,
        )
        expected_payload = _payload(record)
        if type(envelope["row_count"]) is not int:
            raise ValueError("row_count must be integer")
        supplied_payload = dict(envelope)
        del supplied_payload["content_hash"]
        if supplied_payload != expected_payload:
            raise ValueError("cache metadata mismatch")
        if hashlib.sha256(canonical_json(supplied_payload)).hexdigest() != record.content_hash:
            raise ValueError("cache content hash mismatch")
        return record
    except (ValueError, TypeError, KeyError, UnicodeError, InvalidOperation, RecursionError) as exc:
        raise CacheCorruptError("cache JSON violates its integrity or data contract") from exc
