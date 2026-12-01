"""Windows local exact-request storage with nonblocking writer locks and CAS."""

import errno
import os
import stat
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from re import fullmatch
from typing import BinaryIO

from quantpilot.data.cache.codec import (
    MAX_RECORD_BYTES,
    decode_record,
    encode_record,
    make_record,
)
from quantpilot.data.cache.models import (
    NORMALIZED_SCHEMA_VERSION,
    CacheIdentity,
    CacheRecord,
    validate_identity,
)
from quantpilot.data.contracts import DailyBarsResult
from quantpilot.errors import (
    CacheConflictError,
    CacheCorruptError,
    CacheIncompatibleError,
    CacheUnavailableError,
    DataValidationError,
)
from quantpilot.paths import validate_path

_READ_CHUNK_BYTES = 64 * 1024


def _read_bytes(stream: BinaryIO) -> bytes:
    """Bound memory reservations and enforce the limit even if an open file grows."""
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = stream.read(min(_READ_CHUNK_BYTES, MAX_RECORD_BYTES - total + 1))
        if not chunk:
            return b"".join(chunks)
        total += len(chunk)
        if total > MAX_RECORD_BYTES:
            raise CacheCorruptError("cache record exceeds 32 MiB limit")
        chunks.append(chunk)


def _regular(path: Path, *, directory: bool = False) -> bool:
    """Reject links/reparse points and nonordinary objects; return False only if absent."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if stat.S_ISLNK(info.st_mode) or (
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise CacheUnavailableError("cache paths must not be links or reparse points")
    valid = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)
    if not valid:
        raise CacheUnavailableError("cache path has an unexpected filesystem type")
    return True


class LocalDailyBarsCache:
    """A local Windows directory; constructing this object performs no filesystem I/O."""

    def __init__(self, root: Path) -> None:
        try:
            validate_path(root)
            absolute = root.absolute()
            validate_path(absolute)
            if absolute.drive.startswith("\\\\"):
                raise ValueError("UNC cache roots are unsupported")
        except (ValueError, OSError) as exc:
            raise DataValidationError("cache root must be a valid local pathlib.Path") from exc
        self.root = absolute

    def _identity(self, identity: CacheIdentity) -> CacheIdentity:
        checked = validate_identity(identity)
        if checked.normalized_schema_version != NORMALIZED_SCHEMA_VERSION:
            raise CacheIncompatibleError("unsupported normalized schema version")
        if os.name != "nt":
            raise CacheUnavailableError("local cache storage currently supports Windows only")
        return checked

    def _root_exists(self) -> bool:
        # Also reject junctions in existing ancestors before creating any directories.
        for parent in reversed((self.root, *self.root.parents)):
            if not _regular(parent, directory=True):
                if parent == Path(self.root.anchor):
                    raise CacheUnavailableError("cache filesystem anchor is unavailable")
                return False
        return True

    def read(self, identity: CacheIdentity) -> CacheRecord | None:
        """Return a validated record, or None only when its ordinary file is absent."""
        checked = self._identity(identity)
        try:
            if not self._root_exists():
                return None
            path = self.root / f"{checked.key}.json"
            if not _regular(path):
                return None
            with path.open("rb") as stream:
                data = _read_bytes(stream)
            return decode_record(data, checked)
        except OSError as exc:
            raise CacheUnavailableError("cannot read local cache") from exc

    @contextmanager
    def _writer_lock(self, identity: CacheIdentity) -> Iterator[None]:
        import msvcrt

        lock_path = self.root / f"{identity.key}.lock"
        _regular(lock_path)
        descriptor = os.open(lock_path, os.O_RDWR | os.O_CREAT | os.O_BINARY, 0o600)
        try:
            os.lseek(descriptor, 0, os.SEEK_SET)
            try:
                msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                if exc.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                    raise CacheConflictError("another writer holds the cache key lock") from exc
                raise
            try:
                yield
            finally:
                os.lseek(descriptor, 0, os.SEEK_SET)
                msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
        finally:
            os.close(descriptor)

    def write(
        self,
        identity: CacheIdentity,
        result: DailyBarsResult,
        observed_at: datetime,
        *,
        refresh_reason: str,
        expected_revision: str | None,
    ) -> CacheRecord:
        """Atomically publish only if the locked current revision matches the expectation."""
        checked = self._identity(identity)
        if expected_revision is not None and (
            not isinstance(expected_revision, str)
            or fullmatch(r"[0-9a-f]{32}", expected_revision) is None
        ):
            raise DataValidationError("expected_revision must be a revision token or None")
        # Invalid caller data must fail before creating filesystem objects.
        record = make_record(
            checked,
            result,
            observed_at,
            refresh_reason=refresh_reason,
            previous_revision=expected_revision,
        )
        encoded = encode_record(record)
        published = False
        try:
            if not self._root_exists():
                self.root.mkdir(parents=True, exist_ok=True)
            if not self._root_exists():
                raise CacheUnavailableError("cache root is unavailable")
            with self._writer_lock(checked):
                current = self.read(checked)
                actual_revision = current.revision if current is not None else None
                if actual_revision != expected_revision:
                    raise CacheConflictError("cache revision changed before publication")
                target = self.root / f"{checked.key}.json"
                temporary: Path | None = None
                try:
                    descriptor, name = tempfile.mkstemp(
                        prefix=f".{checked.key}.", suffix=".tmp", dir=self.root
                    )
                    temporary = Path(name)
                    with os.fdopen(descriptor, "wb") as stream:
                        stream.write(encoded)
                        stream.flush()
                        os.fsync(stream.fileno())
                    with temporary.open("rb") as stream:
                        verified = decode_record(_read_bytes(stream), checked)
                    if verified != record:
                        raise CacheUnavailableError("temporary cache verification mismatch")
                    os.replace(temporary, target)
                    temporary = None
                    published = True
                finally:
                    if temporary is not None:
                        temporary.unlink()
            return record
        except OSError as exc:
            if published:
                raise CacheUnavailableError(
                    "cache was published but writer resource release failed; "
                    "inspect revision before retry"
                ) from exc
            raise CacheUnavailableError("cannot atomically publish local cache") from exc
