"""Bounded offline cache measurements using exclusively artificial daily bars."""

import argparse
import json
import platform
import sys
import tempfile
import time
import tracemalloc
from collections.abc import Callable, Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import TypeVar

from quantpilot import __version__
from quantpilot.data.cache.codec import decode_record, encode_record, make_record
from quantpilot.data.cache.models import CacheIdentity
from quantpilot.data.cache.store import LocalDailyBarsCache
from quantpilot.data.contracts import (
    DailyBarsRequest,
    DailyBarsResult,
    DateRange,
    OHLCVBar,
    StockSymbol,
)

_T = TypeVar("_T")
_MAX_ROWS = 10_000
_MAX_CASES = 6
_READS = 5


def _measure(operation: Callable[[], _T]) -> tuple[_T, dict[str, float | int]]:
    tracemalloc.start()
    try:
        started = time.perf_counter()
        value = operation()
        elapsed = time.perf_counter() - started
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    return value, {"elapsed_seconds": elapsed, "peak_traced_bytes": peak}


def _synthetic_result(rows: int) -> DailyBarsResult:
    symbol = StockSymbol.parse("600000.SH")
    first = date(2000, 1, 1)
    request = DailyBarsRequest(symbol, DateRange(first, first + timedelta(days=rows - 1)))
    bars = tuple(
        OHLCVBar(
            symbol,
            first + timedelta(days=index),
            Decimal("10.0000"),
            Decimal("12.0000"),
            Decimal("9.0000"),
            Decimal("11.0000"),
            100 + index,
            Decimal("11.0000") * (100 + index),
        )
        for index in range(rows)
    )
    return DailyBarsResult(request, bars, "synthetic-cache-benchmark", is_synthetic=True)


def _case(root: Path, rows: int) -> dict[str, object]:
    result = _synthetic_result(rows)
    identity = CacheIdentity(result.request, result.provider, "synthetic-benchmark", "1", "1", True)
    observed = datetime.now(UTC)

    def build() -> bytes:
        return encode_record(make_record(identity, result, observed, refresh_reason="benchmark"))

    encoded, encode_metrics = _measure(build)
    decoded, decode_metrics = _measure(lambda: decode_record(encoded, identity))
    if decoded.result != result:
        raise RuntimeError("synthetic codec round-trip changed values")
    cache = LocalDailyBarsCache(root)
    cache.write(identity, result, observed, refresh_reason="benchmark", expected_revision=None)
    measurements: list[dict[str, float | int]] = []
    for _ in range(_READS):
        record, metrics = _measure(lambda: cache.read(identity))
        if record is None or record.result != result:
            raise RuntimeError("synthetic cache read changed values or missed")
        measurements.append(metrics)
    return {
        "row_count": rows,
        "is_synthetic": True,
        "provider": result.provider,
        "file_size_bytes": (root / f"{identity.key}.json").stat().st_size,
        "make_record_and_encode": encode_metrics,
        "decode": decode_metrics,
        "cache_reads": measurements,
    }


def _row_count(value: str) -> int:
    try:
        count = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("row counts must be integers") from exc
    if not 1 <= count <= _MAX_ROWS:
        raise argparse.ArgumentTypeError(f"row counts must be between 1 and {_MAX_ROWS}")
    return count


def main(argv: Sequence[str] | None = None) -> int:
    """Measure bounded synthetic cases in one uniquely owned temporary directory."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work-dir", type=Path, required=True)
    parser.add_argument("--rows", type=_row_count, nargs="+", default=[250, 1000, 5000])
    args = parser.parse_args(argv)
    counts: list[int] = args.rows
    if len(counts) > _MAX_CASES or len(set(counts)) != len(counts):
        parser.error(f"provide at most {_MAX_CASES} distinct row counts")
    work_dir: Path = args.work_dir
    work_dir = work_dir.resolve(strict=True)
    if not work_dir.is_dir() or work_dir.drive.startswith("\\\\"):
        parser.error("--work-dir must be an existing local directory")
    started_at = datetime.now(UTC)
    temporary = tempfile.TemporaryDirectory(prefix="quantpilot-benchmark-", dir=work_dir)
    root = Path(temporary.name).resolve(strict=True)
    # Resolve and verify the absolute deletion target before entering automatic cleanup.
    if root == work_dir or not root.is_relative_to(work_dir):
        raise RuntimeError("temporary benchmark directory escaped --work-dir")
    with temporary:
        cases = [_case(root, count) for count in counts]
    summary = {
        "schema_version": 1,
        "started_at_utc": started_at.isoformat(),
        "finished_at_utc": datetime.now(UTC).isoformat(),
        "python": sys.version,
        "platform": platform.platform(),
        "quantpilot_version": __version__,
        "is_synthetic": True,
        "method": {
            "data": "Artificial consecutive calendar dates; not a trading calendar or market data.",
            "decimal": "Exact Decimal text, including trailing zeros; round-trip equality checked.",
            "memory": "tracemalloc peak per operation; input generation excluded; not process RSS.",
            "timing": "perf_counter with tracemalloc; one codec run and five reads per case.",
            "read_cache": "Repeated local reads may use operating-system file caches.",
            "scope": "Single-machine baseline; no throughput or production performance guarantee.",
            "cleanup": "Only this run's verified temporary directory is removed.",
        },
        "cases": cases,
    }
    print(json.dumps(summary, ensure_ascii=True, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
