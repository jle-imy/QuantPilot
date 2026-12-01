"""Verify the local SQLite personal pool with synthetic prices and temporary files."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from threading import Barrier

import pytest

from quantpilot.data.contracts import OHLCVBar, StockSymbol
from quantpilot.errors import DataValidationError
from quantpilot.screener import personal_store
from quantpilot.screener.personal_store import PersonalPoolStore, PoolSummary
from quantpilot.screener.service import DailyHistory, ScreenDay
from quantpilot.screener.terminal_csv import read_terminal_csv

_CODE = "601398.SH"
_OTHER = "000001.SZ"
_FIRST = date(2026, 3, 2)
_SECOND = date(2026, 3, 3)
_THIRD = date(2026, 3, 4)
_FOURTH = date(2026, 3, 5)
_RECEIVED = datetime(2026, 3, 6, 6, tzinfo=UTC)
_VOLUME = 2**63 - 1


def _history(
    *days, code=_CODE, close="10.1000000000000000000120", factor="1.23000", volume=_VOLUME
):
    symbol = StockSymbol.parse(code)
    rows = []
    for day in days:
        bar = OHLCVBar(
            symbol,
            day,
            Decimal("10.000"),
            Decimal("12.00"),
            Decimal("9.00"),
            Decimal(close),
            volume,
            Decimal("12345.060000"),
        )
        rows.append(ScreenDay(day, bar.close, bar.amount, bar, Decimal(factor) if factor else None))
    return DailyHistory(code, tuple(rows))


def test_read_and_delete_on_absent_store_do_not_create_any_path(tmp_path):
    path = tmp_path / "uncreated" / "pool.sqlite3"
    store = PersonalPoolStore(path)
    assert store.summaries() == ()
    assert store.read(_CODE) == DailyHistory(_CODE, ())
    assert store.remove(_CODE) == store.clear() == 0
    assert store.append(DailyHistory(_CODE, ()), "csv_import", _RECEIVED) == 0
    assert not path.parent.exists()


def test_persistence_and_decimal_text_equal_overlap_with_inclusive_cutoff(tmp_path):
    path = tmp_path / "pool 收盘#%.sqlite3"
    seed = _history(_FIRST, _SECOND)
    store = PersonalPoolStore(path)
    assert store.append(seed, "csv_import", _RECEIVED) == 2
    restarted = PersonalPoolStore(path)
    assert restarted.read(_CODE, _FIRST) == _history(_FIRST)
    assert restarted.read(_CODE, _FIRST - timedelta(days=1)).rows == ()
    assert restarted.read(_OTHER).rows == ()
    assert restarted.read(_CODE) == seed
    before = restarted.read(_CODE).rows[0]
    assert str(before.close) == "10.1000000000000000000120"
    assert str(before.adj_factor) == "1.23000"
    assert str(before.amount) == "12345.060000"
    assert before.bar.volume == _VOLUME
    same = _history(_FIRST, _SECOND, close="10.100000000000000000012", factor="1.23")
    assert restarted.append(same, "tushare_daily", _RECEIVED + timedelta(days=1)) == 0
    assert restarted.summaries() == (PoolSummary(_CODE, 2, _FIRST, _SECOND, True, _RECEIVED),)
    with closing(sqlite3.connect(path)) as db:
        raw = db.execute(
            "SELECT typeof(close_cny), close_cny, typeof(volume_shares), volume_shares, "
            "source_kind FROM personal_daily ORDER BY trade_date"
        ).fetchall()
    assert raw == [("text", str(before.close), "integer", _VOLUME, "csv_import")] * 2


def test_newer_only_and_entire_batch_rejected_for_revision_backfill_or_mixed_factor(tmp_path):
    store = PersonalPoolStore(tmp_path / "personal.sqlite3")
    assert store.append(_history(_FIRST, _THIRD), "csv_import", _RECEIVED) == 2
    with pytest.raises(DataValidationError, match="601398.SH.*2026-03-03.*历史冲突.*移除该股"):
        store.append(_history(_SECOND, _FOURTH), "csv_import", _RECEIVED)
    with pytest.raises(DataValidationError, match="历史冲突"):
        store.append(_history(_THIRD, _FOURTH, close="11"), "csv_import", _RECEIVED)
    with pytest.raises(DataValidationError, match="历史冲突"):
        store.append(_history(_THIRD, _FOURTH, factor="1.25"), "csv_import", _RECEIVED)
    with pytest.raises(DataValidationError, match="601398.SH.*2026-03-05.*混用"):
        store.append(_history(_FOURTH, factor=None), "csv_import", _RECEIVED)
    assert store.read(_CODE) == _history(_FIRST, _THIRD)
    assert store.append(_history(_THIRD, _FOURTH), "csv_import", _RECEIVED) == 1
    assert store.read(_CODE) == _history(_FIRST, _THIRD, _FOURTH)


def test_preserve_per_day_receipts_and_validate_import_inputs(tmp_path):
    path = tmp_path / "pool.sqlite3"
    store = PersonalPoolStore(path)
    rows = _history(_FIRST, _SECOND)
    legacy = read_terminal_csv(
        b"ts_code,trade_date,close,amount_cny\n601398.SH,2026-03-02,10,20\n", _CODE, _RECEIVED
    )
    with pytest.raises(DataValidationError, match="OHLCV"):
        store.append(legacy, "csv_import", _RECEIVED)
    with pytest.raises(DataValidationError, match="csv_import"):
        store.append(rows, "unknown", _RECEIVED)
    with pytest.raises(DataValidationError, match="带时区"):
        store.append(rows, "csv_import", _RECEIVED.replace(tzinfo=None))
    with pytest.raises(DataValidationError, match="不能早于"):
        store.append(rows, "csv_import", _RECEIVED - timedelta(days=4))
    with pytest.raises(DataValidationError, match="一一对应"):
        store.append(rows, "csv_import", _RECEIVED, receipts={_FIRST: _RECEIVED})
    with pytest.raises(DataValidationError, match="唯一且按升序"):
        store.append(_history(_SECOND, _FIRST), "csv_import", _RECEIVED)
    with pytest.raises(DataValidationError, match="成交量超出 SQLite 整数范围"):
        store.append(_history(_FIRST, volume=_VOLUME + 1), "csv_import", _RECEIVED)
    assert not path.exists()

    one = datetime(2026, 3, 7, 4, 2, 3, 456789, tzinfo=timezone(timedelta(hours=8)))
    two = _RECEIVED
    assert store.append(rows, "csv_import", one, receipts={_FIRST: one, _SECOND: two}) == 2
    assert store.summaries()[0].received_at == one.astimezone(UTC)
    with closing(sqlite3.connect(path)) as db:
        receipts = db.execute(
            "SELECT received_at FROM personal_daily ORDER BY trade_date"
        ).fetchall()
    assert receipts == [
        (instant.astimezone(UTC).isoformat(timespec="microseconds"),) for instant in (one, two)
    ]


def test_expected_last_date_prevents_resurrection_and_conflicting_update(tmp_path):
    path = tmp_path / "pool.sqlite3"
    store = PersonalPoolStore(path)
    with pytest.raises(DataValidationError, match="末日已变化"):
        store.append(_history(_SECOND), "tushare_daily", _RECEIVED, expected_last_date=_FIRST)
    assert not path.exists()
    store.append(_history(_FIRST), "csv_import", _RECEIVED)
    assert (
        store.append(_history(_SECOND), "tushare_daily", _RECEIVED, expected_last_date=_FIRST) == 1
    )
    with pytest.raises(DataValidationError, match="末日已变化"):
        store.append(_history(_THIRD), "tushare_daily", _RECEIVED, expected_last_date=_FIRST)
    assert store.read(_CODE) == _history(_FIRST, _SECOND)
    assert store.remove(_CODE) == 2
    with pytest.raises(DataValidationError, match="末日已变化"):
        store.append(_history(_THIRD), "tushare_daily", _RECEIVED, expected_last_date=_SECOND)
    assert store.read(_CODE).rows == ()


def test_concurrent_writers_serialize_equivalent_rows(tmp_path):
    path = tmp_path / "pool.sqlite3"
    PersonalPoolStore(path).append(_history(_FIRST), "csv_import", _RECEIVED)

    def append():
        return PersonalPoolStore(path).append(_history(_SECOND), "csv_import", _RECEIVED)

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(append) for _ in range(2)]
        assert sorted(future.result(timeout=10) for future in futures) == [0, 1]
    assert PersonalPoolStore(path).read(_CODE) == _history(_FIRST, _SECOND)


def test_concurrent_first_writers_publish_only_one_complete_schema(tmp_path, monkeypatch):
    path = tmp_path / "pool.sqlite3"
    real_link = personal_store.link
    ready = Barrier(2, timeout=10)

    def link_when_both_staged(staged, target):
        ready.wait()
        real_link(staged, target)

    def append():
        return PersonalPoolStore(path).append(_history(_FIRST), "csv_import", _RECEIVED)

    monkeypatch.setattr(personal_store, "link", link_when_both_staged)
    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(append) for _ in range(2)]
        assert sorted(future.result(timeout=15) for future in futures) == [0, 1]
    assert PersonalPoolStore(path).read(_CODE) == _history(_FIRST)
    assert list(tmp_path.iterdir()) == [path]


def test_failed_schema_publication_does_not_block_retry(tmp_path, monkeypatch):
    path = tmp_path / "pool.sqlite3"
    store = PersonalPoolStore(path)

    def fail_link(staged, target):
        raise OSError("simulated publication failure")

    with monkeypatch.context() as patch:
        patch.setattr(personal_store, "link", fail_link)
        with pytest.raises(DataValidationError, match="无法读取或写入"):
            store.append(_history(_FIRST), "csv_import", _RECEIVED)
    assert not list(tmp_path.iterdir())
    assert store.append(_history(_FIRST), "csv_import", _RECEIVED) == 1


def test_remove_clear_and_foreign_database_protection(tmp_path):
    path = tmp_path / "pool.sqlite3"
    store = PersonalPoolStore(path)
    store.append(_history(_FIRST), "csv_import", _RECEIVED)
    store.append(_history(_FIRST, _SECOND, code=_OTHER, factor=None), "csv_import", _RECEIVED)
    assert [summary.symbol for summary in store.summaries()] == [_OTHER, _CODE]
    assert store.remove(_CODE) == 1
    assert store.remove(_CODE) == 0
    assert store.summaries() == (PoolSummary(_OTHER, 2, _FIRST, _SECOND, False, _RECEIVED),)
    assert store.clear() == 2
    assert path.is_file()
    assert store.clear() == 0 and store.summaries() == ()
    assert store.append(_history(_FIRST), "csv_import", _RECEIVED) == 1

    foreign = tmp_path / "unrelated.sqlite3"
    with closing(sqlite3.connect(foreign)) as db, db:
        db.execute("CREATE TABLE unrelated(content TEXT)")
        db.execute("INSERT INTO unrelated VALUES ('do not delete')")
    foreign_store = PersonalPoolStore(foreign)
    before = foreign.read_bytes()
    for operation in (
        foreign_store.clear,
        foreign_store.summaries,
        lambda: foreign_store.remove(_CODE),
        lambda: foreign_store.append(_history(_FIRST), "csv_import", _RECEIVED),
    ):
        with pytest.raises(DataValidationError, match="不是 QuantPilot"):
            operation()
    assert foreign.read_bytes() == before


def test_existing_empty_invalid_version_and_corrupt_rows_fail_explicitly(tmp_path):
    empty = tmp_path / "empty.sqlite3"
    empty.touch()
    with pytest.raises(DataValidationError, match="不是 QuantPilot"):
        PersonalPoolStore(empty).append(_history(_FIRST), "csv_import", _RECEIVED)
    assert empty.read_bytes() == b""

    path = tmp_path / "bad.sqlite3"
    store = PersonalPoolStore(path)
    store.append(_history(_FIRST), "csv_import", _RECEIVED)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE personal_daily SET close_cny='NaN'")
    with pytest.raises(DataValidationError, match="损坏或无效的日线"):
        store.read(_CODE)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("PRAGMA user_version = 99")
    with pytest.raises(DataValidationError, match="版本不受支持"):
        store.clear()
