"""Independent offline integration checks of cache safety boundaries."""

import hashlib
import json
import os
import subprocess
import sys
import time
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from quantpilot.data.cache.codec import decode_record, encode_record, make_record
from quantpilot.data.cache.models import CacheIdentity, canonical_json
from quantpilot.data.cache.store import LocalDailyBarsCache
from quantpilot.data.contracts import Adjustment, DailyBarsRequest, DateRange, StockSymbol
from quantpilot.data.synthetic import SyntheticDailyBarsProvider
from quantpilot.errors import CacheConflictError, CacheCorruptError, CacheUnavailableError

_NOW = datetime(2024, 1, 8, tzinfo=UTC)


def _identity() -> CacheIdentity:
    request = DailyBarsRequest(
        StockSymbol.parse("600000.SH"), DateRange(date(2024, 1, 2), date(2024, 1, 5))
    )
    return CacheIdentity(request, "synthetic-fixture", "synthetic", "1", "1", True)


def _write(cache: LocalDailyBarsCache) -> object:
    identity = _identity()
    return cache.write(
        identity,
        SyntheticDailyBarsProvider().fetch_daily(identity.request),
        _NOW,
        refresh_reason="initial",
        expected_revision=None,
    )


@pytest.mark.parametrize("field", ["row_count", "actual_first_date", "units", "bars"])
def test_rehashed_invalid_metadata_still_fails_contract_validation(field: str) -> None:
    identity = _identity()
    result = SyntheticDailyBarsProvider().fetch_daily(identity.request)
    payload = json.loads(
        encode_record(
            make_record(
                identity,
                result,
                _NOW,
                refresh_reason="offline-test",
            )
        )
    )
    if field == "row_count":
        payload[field] = True
    elif field == "actual_first_date":
        payload[field] = "2024-01-03"
    elif field == "units":
        payload[field]["volume"] = "lot"
    else:
        payload[field][0]["volume"] = True
    del payload["content_hash"]
    payload["content_hash"] = hashlib.sha256(canonical_json(payload)).hexdigest()
    with pytest.raises(CacheCorruptError):
        decode_record(canonical_json(payload), identity)


def test_store_isolates_source_synthetic_and_factor_snapshot(tmp_path: Path) -> None:
    cache = LocalDailyBarsCache(tmp_path / "cache")
    identity = _identity()
    result = SyntheticDailyBarsProvider().fetch_daily(identity.request)
    identities = [
        identity,
        replace(identity, source="other-source"),
        replace(identity, is_synthetic=False),
        replace(
            identity,
            request=replace(identity.request, adjustment=Adjustment.QFQ),
            adjustment_as_of=date(2024, 1, 8),
        ),
        replace(
            identity,
            request=replace(identity.request, adjustment=Adjustment.QFQ),
            adjustment_as_of=date(2024, 1, 9),
        ),
    ]
    revisions: set[str] = set()
    for item in identities:
        assert cache.read(item) is None
        record = cache.write(
            item,
            replace(
                result,
                request=item.request,
                provider=item.source,
                is_synthetic=item.is_synthetic,
                adjustment_as_of=item.adjustment_as_of,
            ),
            _NOW,
            refresh_reason="isolation-test",
            expected_revision=None,
        )
        revisions.add(record.revision)
    assert len(revisions) == len(identities)
    for item in identities:
        stored = cache.read(item)
        assert stored is not None and stored.identity == item


def _process(script: str, *args: str) -> subprocess.Popen[str]:
    return subprocess.Popen(
        [sys.executable, "-I", "-c", script, *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def _stop(process: subprocess.Popen[str]) -> None:
    if process.poll() is None:
        process.terminate()
    process.communicate(timeout=10)


def _wait_ready(process: subprocess.Popen[str], ready: Path) -> None:
    deadline = time.monotonic() + 10
    while not ready.exists():
        if process.poll() is not None:
            out, err = process.communicate(timeout=5)
            pytest.fail(f"child exited before readiness: {out} {err}")
        if time.monotonic() >= deadline:
            pytest.fail("child readiness timed out")
        time.sleep(0.01)


def test_import_and_construction_do_not_create_cache_directory(tmp_path: Path) -> None:
    root = tmp_path / "must-not-exist"
    script = """
import sys
from pathlib import Path
from quantpilot.data.cache.store import LocalDailyBarsCache
LocalDailyBarsCache(Path(sys.argv[1]))
assert not Path(sys.argv[1]).exists()
"""
    process = _process(script, str(root))
    out, err = process.communicate(timeout=10)
    assert process.returncode == 0, out + err
    assert not root.exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows concurrent CAS integration")
def test_two_processes_cannot_publish_same_expected_revision(tmp_path: Path) -> None:
    root = tmp_path / "cache"
    cache = LocalDailyBarsCache(root)
    _write(cache)
    original = cache.read(_identity())
    assert original is not None
    barrier = tmp_path / "start"
    script = """
import sys, time
from pathlib import Path
from datetime import UTC, date, datetime
from quantpilot.data.cache.models import CacheIdentity
from quantpilot.data.cache.store import LocalDailyBarsCache
from quantpilot.data.contracts import DailyBarsRequest, DateRange, StockSymbol
from quantpilot.data.synthetic import SyntheticDailyBarsProvider
from quantpilot.errors import CacheConflictError
request = DailyBarsRequest(StockSymbol.parse('600000.SH'),
                           DateRange(date(2024,1,2), date(2024,1,5)))
identity = CacheIdentity(request, 'synthetic-fixture', 'synthetic', '1', '1', True)
cache = LocalDailyBarsCache(Path(sys.argv[1]))
result = SyntheticDailyBarsProvider().fetch_daily(request)
Path(sys.argv[4]).write_text('ready', encoding='ascii')
deadline = time.monotonic() + 10
while not Path(sys.argv[3]).exists():
    if time.monotonic() > deadline:
        raise RuntimeError('barrier timeout')
    time.sleep(0.01)
try:
    record = cache.write(identity, result, datetime(2024,1,9,tzinfo=UTC),
                         refresh_reason='concurrent', expected_revision=sys.argv[2])
except CacheConflictError:
    print('conflict', flush=True)
else:
    print('published:' + record.revision, flush=True)
"""
    ready_paths = [tmp_path / f"ready-{index}" for index in range(2)]
    processes = [
        _process(script, str(root), original.revision, str(barrier), str(ready))
        for ready in ready_paths
    ]
    outcomes: list[str] = []
    try:
        for process, ready in zip(processes, ready_paths, strict=True):
            _wait_ready(process, ready)
        barrier.write_text("go", encoding="ascii")
        for process in processes:
            out, err = process.communicate(timeout=15)
            assert process.returncode == 0, out + err
            outcomes.append(out.strip())
    finally:
        for process in processes:
            _stop(process)
    assert outcomes.count("conflict") == 1
    publications = [
        item.removeprefix("published:") for item in outcomes if item.startswith("published:")
    ]
    assert len(publications) == 1
    current = cache.read(_identity())
    assert current is not None and current.revision == publications[0]
    assert current.previous_revision == original.revision


@pytest.mark.skipif(os.name != "nt", reason="Windows byte-lock integration")
def test_process_exit_releases_fixed_lock_without_unlink(tmp_path: Path) -> None:
    import msvcrt

    cache = LocalDailyBarsCache(tmp_path)
    record = cache.write(
        _identity(),
        SyntheticDailyBarsProvider().fetch_daily(_identity().request),
        _NOW,
        refresh_reason="initial",
        expected_revision=None,
    )
    lock_path = tmp_path / f"{_identity().key}.lock"
    script = """
import msvcrt, sys, time
from pathlib import Path
with Path(sys.argv[1]).open('r+b') as stream:
    stream.seek(0)
    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
    Path(sys.argv[2]).write_text('locked', encoding='ascii')
    time.sleep(30)
"""
    ready = tmp_path / "lock-ready"
    process = _process(script, str(lock_path), str(ready))
    try:
        _wait_ready(process, ready)
        with pytest.raises(CacheConflictError):
            cache.write(
                _identity(),
                record.result,
                _NOW,
                refresh_reason="blocked",
                expected_revision=record.revision,
            )
        assert cache.read(_identity()) == record
    finally:
        _stop(process)
    assert lock_path.exists()
    with lock_path.open("r+b") as stream:
        stream.seek(0)
        msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        stream.seek(0)
        msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
    refreshed = cache.write(
        _identity(),
        record.result,
        _NOW,
        refresh_reason="after-process-exit",
        expected_revision=record.revision,
    )
    assert refreshed.previous_revision == record.revision


@pytest.mark.skipif(os.name != "nt", reason="Windows exclusive file handle integration")
def test_occupied_destination_preserves_previous_file(tmp_path: Path) -> None:
    import ctypes

    cache = LocalDailyBarsCache(tmp_path)
    _write(cache)
    old = cache.read(_identity())
    assert old is not None
    target = tmp_path / f"{_identity().key}.json"
    original = target.read_bytes()
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.argtypes = [
        ctypes.c_wchar_p,
        ctypes.c_ulong,
        ctypes.c_ulong,
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.c_ulong,
        ctypes.c_void_p,
    ]
    kernel32.CreateFileW.restype = ctypes.c_void_p
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    # Permit reading while withholding FILE_SHARE_DELETE, forcing atomic replace to fail.
    handle = kernel32.CreateFileW(str(target), 0x80000000, 1, None, 3, 0x80, None)
    assert handle not in (None, ctypes.c_void_p(-1).value)
    try:
        with pytest.raises(CacheUnavailableError):
            cache.write(
                _identity(),
                old.result,
                _NOW,
                refresh_reason="occupied",
                expected_revision=old.revision,
            )
        assert target.read_bytes() == original
    finally:
        assert kernel32.CloseHandle(handle)
    assert cache.read(_identity()) == old
    assert sorted(path.name for path in tmp_path.iterdir()) == [
        f"{_identity().key}.json",
        f"{_identity().key}.lock",
    ]
