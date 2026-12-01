"""Offline cache codec, persistence and publication failure tests."""

import hashlib
import io
import json
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from io import BytesIO
from pathlib import Path

import pytest

from quantpilot.data.cache import codec, store
from quantpilot.data.cache.codec import decode_record, encode_record, make_record
from quantpilot.data.cache.models import CacheIdentity, canonical_json
from quantpilot.data.cache.store import LocalDailyBarsCache
from quantpilot.data.contracts import (
    DailyBarsRequest,
    DailyBarsResult,
    DateRange,
    OHLCVBar,
    StockSymbol,
)
from quantpilot.errors import (
    CacheConflictError,
    CacheCorruptError,
    CacheIncompatibleError,
    CacheUnavailableError,
    DataValidationError,
)

NOW = datetime(2026, 11, 12, 1, 2, 3, 456789, tzinfo=UTC)


def sample() -> tuple[CacheIdentity, DailyBarsResult]:
    symbol = StockSymbol.parse("600000.SH")
    request = DailyBarsRequest(symbol, DateRange(date(2024, 1, 2), date(2024, 1, 5)))
    identity = CacheIdentity(request, "synthetic:fixture", "synthetic", "1", "1", True)
    bar = OHLCVBar(
        symbol,
        date(2024, 1, 2),
        Decimal("10.00"),
        Decimal("11.00"),
        Decimal("9.00"),
        Decimal("10.10"),
        1200,
        Decimal("12120.000"),
    )
    return identity, DailyBarsResult(request, (bar,), identity.source, True)


def payload() -> tuple[CacheIdentity, dict[str, object]]:
    identity, result = sample()
    record = make_record(identity, result, NOW, refresh_reason="initial")
    return identity, json.loads(encode_record(record))


def rehash(value: dict[str, object]) -> bytes:
    value.pop("content_hash", None)
    value["content_hash"] = hashlib.sha256(canonical_json(value)).hexdigest()
    return canonical_json(value)


def test_roundtrip_preserves_decimal_text_and_publication_identity() -> None:
    identity, result = sample()
    first = make_record(identity, result, NOW, refresh_reason="initial")
    second = make_record(identity, result, NOW, refresh_reason="initial")
    assert first.revision != second.revision
    assert first.content_hash != second.content_hash
    encoded = encode_record(first)
    assert b'"open":"10.00"' in encoded
    assert b'"amount":"12120.000"' in encoded
    assert decode_record(encoded, identity) == first


def test_empty_result_roundtrip() -> None:
    identity, result = sample()
    record = make_record(identity, replace(result, bars=()), NOW, refresh_reason="empty")
    assert decode_record(encode_record(record), identity) == record


@pytest.mark.parametrize(
    "data",
    [b"\xff", b"\xef\xbb\xbf{}", b"{}", b"[]", b'{"x":1,"x":2}', b'{"x":NaN}', b'{"x":Infinity}'],
)
def test_strict_json(data: bytes) -> None:
    identity, _ = sample()
    with pytest.raises(CacheCorruptError):
        decode_record(data, identity)


@pytest.mark.parametrize(
    "field,value",
    [
        ("row_count", True),
        ("row_count", 2),
        ("actual_first_date", "2024-01-03"),
        ("actual_last_date", None),
        ("observed_at", "2026-11-12T01:02:03Z"),
        ("observed_at", "2026-11-12T01:02:03.456789+00:00"),
        ("revision", "bad"),
        ("previous_revision", "bad"),
        ("refresh_reason", ""),
        ("cache_key", "0" * 64),
        ("units", {"price": "CNY/share", "volume": "lot", "amount": "CNY"}),
    ],
)
def test_metadata_contract_checked_even_with_valid_hash(field: str, value: object) -> None:
    identity, raw = payload()
    raw[field] = value
    with pytest.raises(CacheCorruptError):
        decode_record(rehash(raw), identity)


@pytest.mark.parametrize(
    "field,value",
    [
        ("open", 10),
        ("open", "NaN"),
        ("open", " 10.00"),
        ("volume", True),
        ("volume", -1),
        ("date", "20240102"),
        ("symbol", "000001.SZ"),
        ("amount", "-1"),
        ("high", "9.50"),
    ],
)
def test_bars_contract_checked_even_with_valid_hash(field: str, value: object) -> None:
    identity, raw = payload()
    raw["bars"][0][field] = value
    with pytest.raises(CacheCorruptError):
        decode_record(rehash(raw), identity)


def test_unknown_versions_and_unknown_fields() -> None:
    identity, raw = payload()
    raw["schema_version"] = 2
    with pytest.raises(CacheIncompatibleError):
        decode_record(rehash(raw), identity)
    identity, raw = payload()
    raw["identity"]["normalized_schema_version"] = 2
    with pytest.raises(CacheIncompatibleError):
        decode_record(rehash(raw), identity)
    identity, raw = payload()
    raw["extra"] = None
    with pytest.raises(CacheCorruptError):
        decode_record(rehash(raw), identity)


def test_future_schema_with_new_shape_is_incompatible() -> None:
    identity, _ = sample()
    with pytest.raises(CacheIncompatibleError):
        decode_record(b'{"schema_version":2,"future_layout":[]}', identity)


@pytest.mark.parametrize("version_field", ["identity_version", "normalized_schema_version"])
def test_future_identity_versions_with_new_fields_are_incompatible(version_field: str) -> None:
    identity, raw = payload()
    raw["identity"][version_field] = 2
    raw["identity"]["future_layout"] = []
    with pytest.raises(CacheIncompatibleError):
        decode_record(rehash(raw), identity)


def test_unavailable_filesystem_anchor_is_not_miss(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    identity, _ = sample()
    real_regular = store._regular
    anchor = Path(tmp_path.anchor)

    def missing_anchor(path: Path, *, directory: bool = False) -> bool:
        return False if path == anchor else real_regular(path, directory=directory)

    monkeypatch.setattr(store, "_regular", missing_anchor)
    with pytest.raises(CacheUnavailableError, match="anchor"):
        LocalDailyBarsCache(tmp_path).read(identity)


def test_hash_tamper_and_forged_frozen_models() -> None:
    identity, raw = payload()
    raw["refresh_reason"] = "tampered"
    with pytest.raises(CacheCorruptError):
        decode_record(canonical_json(raw), identity)
    identity, result = sample()
    object.__setattr__(result.bars[0], "volume", -1)
    with pytest.raises(DataValidationError):
        make_record(identity, result, NOW, refresh_reason="invalid")


def test_size_limit_on_read_and_write(monkeypatch: pytest.MonkeyPatch) -> None:
    identity, result = sample()
    record = make_record(identity, result, NOW, refresh_reason="initial")
    monkeypatch.setattr(codec, "MAX_RECORD_BYTES", 16)
    with pytest.raises(CacheCorruptError):
        encode_record(record)
    with pytest.raises(CacheCorruptError):
        decode_record(b" " * 17, identity)


def test_chunked_read_accepts_exact_limit_and_rejects_growth(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(store, "MAX_RECORD_BYTES", 8)
    monkeypatch.setattr(store, "_READ_CHUNK_BYTES", 4)
    assert store._read_bytes(io.BytesIO(b"abcdefgh")) == b"abcdefgh"

    class GrowingFile(io.BytesIO):
        def read(self, size: int = -1) -> bytes:
            chunk = super().read(size)
            if self.tell() == 4:
                self.write(b"efghi")
                self.seek(4)
            return chunk

    with pytest.raises(CacheCorruptError, match="limit"):
        store._read_bytes(GrowingFile(b"abcd"))


def test_disk_read_and_temporary_verification_enforce_limit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    identity, result = sample()
    cache = LocalDailyBarsCache(tmp_path)
    target = tmp_path / f"{identity.key}.json"
    target.write_bytes(b"x" * 9)
    monkeypatch.setattr(store, "MAX_RECORD_BYTES", 8)
    with pytest.raises(CacheCorruptError, match="limit"):
        cache.read(identity)
    target.unlink()
    with pytest.raises(CacheCorruptError, match="limit"):
        cache.write(identity, result, NOW, refresh_reason="initial", expected_revision=None)
    assert not target.exists()
    assert list(tmp_path.glob(f".{identity.key}.*.tmp")) == []


def test_constructor_and_miss_do_not_create_files(tmp_path: Path) -> None:
    root = tmp_path / "absent" / "cache"
    cache = LocalDailyBarsCache(root)
    identity, _ = sample()
    assert not root.exists()
    assert cache.read(identity) is None
    assert not root.exists()


def test_chunked_read_enforces_size_even_without_trusting_file_metadata(monkeypatch):
    monkeypatch.setattr(store, "MAX_RECORD_BYTES", 100_000)
    assert store._read_bytes(BytesIO(b"x" * 100_000)) == b"x" * 100_000
    with pytest.raises(CacheCorruptError):
        store._read_bytes(BytesIO(b"x" * 100_001))


def test_small_file_read_does_not_request_the_full_limit():
    class TrackingStream(BytesIO):
        def read(self, size=-1):
            assert 0 < size <= 64 * 1024
            return super().read(size)

    assert store._read_bytes(TrackingStream(b"small")) == b"small"


def test_unlock_failure_after_publish_is_explicit_and_new_record_is_valid(tmp_path, monkeypatch):
    import msvcrt

    identity, result = sample()
    cache = LocalDailyBarsCache(tmp_path)
    old = cache.write(identity, result, NOW, refresh_reason="initial", expected_revision=None)
    original_locking = msvcrt.locking

    def fail_unlock(fd, mode, count):
        if mode == msvcrt.LK_UNLCK:
            raise OSError("artificial resource release failure")
        original_locking(fd, mode, count)

    monkeypatch.setattr(msvcrt, "locking", fail_unlock)
    with pytest.raises(CacheUnavailableError, match="was published"):
        cache.write(identity, result, NOW, refresh_reason="refresh", expected_revision=old.revision)
    current = cache.read(identity)
    assert current is not None and current.revision != old.revision
    assert current.previous_revision == old.revision and current.result == old.result
    assert not list(tmp_path.glob("*.tmp"))


@pytest.mark.parametrize("failure", ["permission", "disk_full"])
def test_creation_permission_and_partial_write_failure_preserve_old_bytes(
    tmp_path, monkeypatch, failure
):
    import errno

    identity, result = sample()
    cache = LocalDailyBarsCache(tmp_path)
    old = cache.write(identity, result, NOW, refresh_reason="initial", expected_revision=None)
    target = tmp_path / f"{identity.key}.json"
    original = target.read_bytes()
    if failure == "permission":

        def forbidden_temp(*args, **kwargs):
            raise PermissionError(errno.EACCES, "artificial permission failure")

        monkeypatch.setattr(store.tempfile, "mkstemp", forbidden_temp)
    else:
        real_fdopen = store.os.fdopen

        class PartialWriter:
            def __init__(self, descriptor, mode):
                self.stream = real_fdopen(descriptor, mode)

            def __enter__(self):
                return self

            def __exit__(self, *args):
                self.stream.close()

            def write(self, value):
                self.stream.write(value[: len(value) // 2])
                raise OSError(errno.ENOSPC, "artificial full disk")

        monkeypatch.setattr(store.os, "fdopen", PartialWriter)
    with pytest.raises(CacheUnavailableError) as caught:
        cache.write(identity, result, NOW, refresh_reason="refresh", expected_revision=old.revision)
    assert caught.value.__cause__.errno == (
        errno.EACCES if failure == "permission" else errno.ENOSPC
    )
    assert target.read_bytes() == original
    assert cache.read(identity) == old
    assert not list(tmp_path.glob("*.tmp"))


def test_disk_create_cas_and_stale_writer(tmp_path: Path) -> None:
    cache = LocalDailyBarsCache(tmp_path)
    identity, result = sample()
    first = cache.write(identity, result, NOW, refresh_reason="initial", expected_revision=None)
    assert cache.read(identity) == first
    with pytest.raises(CacheConflictError):
        cache.write(identity, result, NOW, refresh_reason="duplicate", expected_revision=None)
    second = cache.write(
        identity, result, NOW, refresh_reason="refresh", expected_revision=first.revision
    )
    assert second.previous_revision == first.revision
    assert second.revision != first.revision
    with pytest.raises(CacheConflictError):
        cache.write(identity, result, NOW, refresh_reason="stale", expected_revision=first.revision)
    assert cache.read(identity) == second
    assert (tmp_path / f"{identity.key}.lock").exists()


@pytest.mark.parametrize("unknown", [False, True])
def test_bad_existing_file_cannot_be_overwritten(tmp_path: Path, unknown: bool) -> None:
    identity, result = sample()
    target = tmp_path / f"{identity.key}.json"
    _, raw = payload()
    raw["schema_version"] = 999
    bad = rehash(raw) if unknown else b"broken"
    target.write_bytes(bad)
    cache = LocalDailyBarsCache(tmp_path)
    expected_error = CacheIncompatibleError if unknown else CacheCorruptError
    with pytest.raises(expected_error):
        cache.write(identity, result, NOW, refresh_reason="refresh", expected_revision=None)
    assert target.read_bytes() == bad


@pytest.mark.parametrize("failure", ["fsync", "replace", "verify"])
def test_failure_before_publication_preserves_old_and_foreign_temp(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    failure: str,
) -> None:
    identity, result = sample()
    cache = LocalDailyBarsCache(tmp_path)
    first = cache.write(identity, result, NOW, refresh_reason="initial", expected_revision=None)
    target = tmp_path / f"{identity.key}.json"
    original = target.read_bytes()
    foreign = tmp_path / ".unrelated.tmp"
    foreign.write_bytes(b"keep")

    def fail(*args: object, **kwargs: object) -> object:
        raise OSError("injected failure")

    if failure == "verify":
        real_decode = store.decode_record
        calls = 0

        def fail_verify(data: bytes, expected: CacheIdentity) -> object:
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError("temporary readback failure")
            return real_decode(data, expected)

        monkeypatch.setattr(store, "decode_record", fail_verify)
    else:
        monkeypatch.setattr(store.os, failure, fail)
    with pytest.raises(CacheUnavailableError) as error:
        cache.write(
            identity, result, NOW, refresh_reason="refresh", expected_revision=first.revision
        )
    assert isinstance(error.value.__cause__, OSError)
    assert target.read_bytes() == original
    assert foreign.read_bytes() == b"keep"
    assert list(tmp_path.glob(f".{identity.key}.*.tmp")) == []


def test_wrong_filesystem_types_are_unavailable(tmp_path: Path) -> None:
    identity, result = sample()
    root_file = tmp_path / "file"
    root_file.write_bytes(b"x")
    with pytest.raises(CacheUnavailableError):
        LocalDailyBarsCache(root_file).read(identity)
    cache = LocalDailyBarsCache(tmp_path)
    (tmp_path / f"{identity.key}.json").mkdir()
    with pytest.raises(CacheUnavailableError):
        cache.read(identity)
    with pytest.raises(CacheUnavailableError):
        cache.write(identity, result, NOW, refresh_reason="initial", expected_revision=None)


def test_invalid_expected_revision_and_unsupported_identity_do_not_create_root(
    tmp_path: Path,
) -> None:
    identity, result = sample()
    root = tmp_path / "absent"
    cache = LocalDailyBarsCache(root)
    with pytest.raises(DataValidationError):
        cache.write(identity, result, NOW, refresh_reason="initial", expected_revision="bad")
    with pytest.raises(CacheIncompatibleError):
        cache.read(replace(identity, normalized_schema_version=2))
    assert not root.exists()
