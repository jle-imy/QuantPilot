"""Explicit, local persistence of the personal pool's unadjusted daily observations."""

import sqlite3
from collections.abc import Iterator, Mapping
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from os import link
from pathlib import Path
from tempfile import TemporaryDirectory

from quantpilot.data.contracts import OHLCVBar, StockSymbol
from quantpilot.errors import DataValidationError
from quantpilot.screener.inputs import exchange_close
from quantpilot.screener.service import DailyHistory, ScreenDay

_APPLICATION_ID = 0x5150504C  # QPPL
_SCHEMA_VERSION = 1
_MAX_VOLUME = 2**63 - 1
_CREATE = """CREATE TABLE personal_daily (
    symbol TEXT NOT NULL,
    trade_date TEXT NOT NULL,
    open_cny TEXT NOT NULL,
    high_cny TEXT NOT NULL,
    low_cny TEXT NOT NULL,
    close_cny TEXT NOT NULL,
    volume_shares INTEGER NOT NULL CHECK (typeof(volume_shares) = 'integer' AND volume_shares >= 0),
    amount_cny TEXT,
    adj_factor TEXT,
    source_kind TEXT NOT NULL CHECK (source_kind IN ('csv_import', 'tushare_daily')),
    received_at TEXT NOT NULL,
    PRIMARY KEY (symbol, trade_date)
)"""
_BAR_FIELDS = (
    "trade_date, open_cny, high_cny, low_cny, close_cny, volume_shares, amount_cny, adj_factor"
)
_STORAGE_ERROR = "个人池数据库无法读取或写入。请检查文件状态。"
_STALE_HISTORY = "个人池中该股的末日已变化，请重新读取个人池后重试。"
_REIMPORT = "如需修订或补回历史，请先移除该股再重新导入。"


@dataclass(frozen=True, slots=True)
class PoolSummary:
    """Coverage and latest receipt of one symbol in the local store."""

    symbol: str
    count: int
    first_date: date
    last_date: date
    has_adj_factor: bool
    received_at: datetime


def _receipt(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise DataValidationError("行情接收时间须为带时区的 datetime。")
    return value.astimezone(UTC)


def _check_date(value: date) -> None:
    if not isinstance(value, date) or isinstance(value, datetime):
        raise DataValidationError("交易日期须为不含时分秒的 date。")


def _optional_text(value: Decimal | None) -> str | None:
    return str(value).upper() if value is not None else None


def _validate_schema(db: sqlite3.Connection) -> None:
    application_id = db.execute("PRAGMA application_id").fetchone()[0]
    version = db.execute("PRAGMA user_version").fetchone()[0]
    objects = db.execute(
        "SELECT type, name, sql FROM sqlite_schema WHERE name NOT GLOB 'sqlite_*'"
    ).fetchall()
    if application_id != _APPLICATION_ID:
        raise DataValidationError("该文件不是 QuantPilot 个人池数据库。")
    if version != _SCHEMA_VERSION or objects != [("table", "personal_daily", _CREATE)]:
        raise DataValidationError("个人池数据库结构损坏或版本不受支持。")


def _initialize(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=path.parent, prefix=".personal-pool-") as directory:
        staged = Path(directory) / "market.sqlite3"
        with closing(sqlite3.connect(staged)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(_CREATE)
            db.execute(f"PRAGMA application_id = {_APPLICATION_ID}")
            db.execute(f"PRAGMA user_version = {_SCHEMA_VERSION}")
        try:
            # A same-volume hard link publishes the committed schema without replacing any file.
            link(staged, path)
        except FileExistsError:
            pass


def _decode_history(db: sqlite3.Connection, code: str, cutoff: date | None = None) -> DailyHistory:
    sql = f"SELECT {_BAR_FIELDS} FROM personal_daily WHERE symbol=?"
    args = (code,) if cutoff is None else (code, cutoff.isoformat())
    if cutoff is not None:
        sql += " AND trade_date<=?"
    symbol = StockSymbol.parse(code)
    rows: list[ScreenDay] = []
    try:
        for day, opening, high, low, close, volume, amount, factor in db.execute(
            sql + " ORDER BY trade_date", args
        ):
            if any(type(cell) is not str for cell in (day, opening, high, low, close)):
                raise ValueError("required column is not stored as text")
            if type(volume) is not int:
                raise ValueError("volume is not stored as an integer")
            if any(cell is not None and type(cell) is not str for cell in (amount, factor)):
                raise ValueError("optional column is not stored as text")
            trade_date = date.fromisoformat(day)
            if trade_date.isoformat() != day or (rows and rows[-1].trade_date >= trade_date):
                raise ValueError("noncanonical or duplicate trade date")
            bar = OHLCVBar(
                symbol,
                trade_date,
                Decimal(opening),
                Decimal(high),
                Decimal(low),
                Decimal(close),
                volume,
                Decimal(amount) if amount is not None else None,
            )
            adj_factor = Decimal(factor) if factor is not None else None
            rows.append(ScreenDay(trade_date, bar.close, bar.amount, bar, adj_factor))
        return DailyHistory(code, tuple(rows))
    except (ValueError, ArithmeticError) as exc:
        raise DataValidationError("个人池数据库存在损坏或无效的日线记录。") from exc


class PersonalPoolStore:
    """Local personal pool stored in one application-specific SQLite file."""

    def __init__(self, path: Path) -> None:
        if not isinstance(path, Path):
            raise DataValidationError("个人池数据库位置须为 pathlib.Path。")
        self.path = path.absolute()

    @contextmanager
    def _database(
        self, *, write: bool = False, create: bool = False
    ) -> Iterator[sqlite3.Connection | None]:
        try:
            if create and not self.path.exists():
                _initialize(self.path)
            if not self.path.exists():
                yield None
                return
            mode = "rw" if write else "ro"
            uri = f"{self.path.as_uri()}?mode={mode}"
            with closing(sqlite3.connect(uri, uri=True)) as db, db:
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                _validate_schema(db)
                yield db
        except (OSError, sqlite3.Error) as exc:
            raise DataValidationError(_STORAGE_ERROR) from exc

    def append(
        self,
        history: DailyHistory,
        source_kind: str,
        received_at: datetime,
        *,
        receipts: Mapping[date, datetime] | None = None,
        expected_last_date: date | None = None,
    ) -> int:
        """Append newer rows atomically and leave equivalent overlap unchanged."""
        if not isinstance(history, DailyHistory):
            raise DataValidationError("个人池追加需要 DailyHistory。")
        if not isinstance(source_kind, str) or source_kind not in {"csv_import", "tushare_daily"}:
            raise DataValidationError("个人池来源须为 csv_import 或 tushare_daily。")
        default_receipt = _receipt(received_at)
        if expected_last_date is not None:
            _check_date(expected_last_date)
        if receipts is not None and (
            not isinstance(receipts, Mapping)
            or set(receipts) != {row.trade_date for row in history.rows}
        ):
            raise DataValidationError("逐日日线接收时间须与导入日期一一对应。")
        if not history.rows:
            return 0

        rows = []
        symbol: StockSymbol | None = None
        previous: date | None = None
        for row in history.rows:
            bar = row.bar
            if bar is None:
                raise DataValidationError("个人池需要完整的开高低收和成交量（OHLCV）。")
            symbol = bar.symbol if symbol is None else symbol
            day = bar.trade_date
            if symbol != bar.symbol or (previous is not None and day <= previous):
                raise DataValidationError("个人池追加须为同一证券，交易日期须唯一且按升序排列。")
            if bar.volume > _MAX_VOLUME:
                raise DataValidationError(f"{symbol} 在 {day} 的成交量超出 SQLite 整数范围。")
            row_receipt = default_receipt if receipts is None else _receipt(receipts[day])
            if row_receipt < exchange_close(day):
                raise DataValidationError(f"{day} 的行情接收时间不能早于当日收盘。")
            rows.append(
                (
                    str(symbol),
                    day.isoformat(),
                    str(bar.open).upper(),
                    str(bar.high).upper(),
                    str(bar.low).upper(),
                    str(bar.close).upper(),
                    bar.volume,
                    _optional_text(bar.amount),
                    _optional_text(row.adj_factor),
                    source_kind,
                    row_receipt.isoformat(timespec="microseconds"),
                )
            )
            previous = day

        assert symbol is not None
        code = str(symbol)
        with self._database(write=True, create=expected_last_date is None) as db:
            if db is None:
                raise DataValidationError(_STALE_HISTORY)
            existing = _decode_history(db, code).rows
            last = existing[-1].trade_date if existing else None
            if expected_last_date is not None and last != expected_last_date:
                raise DataValidationError(_STALE_HISTORY)
            by_date = {row.trade_date: row for row in existing}
            factor_conflict = bool(existing) and (
                (existing[0].adj_factor is None) != (history.rows[0].adj_factor is None)
            )
            added = []
            for row, fields in zip(history.rows, rows, strict=True):
                if last is None or row.trade_date > last:
                    if factor_conflict:
                        raise DataValidationError(
                            f"{code} 在 {row.trade_date} 与个人池混用有因子和无因子的日线。"
                            f"{_REIMPORT}"
                        )
                    added.append(fields)
                elif by_date.get(row.trade_date) != row:
                    raise DataValidationError(
                        f"{code} 在 {row.trade_date} 与个人池历史冲突。{_REIMPORT}"
                    )
            db.executemany(
                "INSERT INTO personal_daily VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", added
            )
            return len(added)

    def summaries(self) -> tuple[PoolSummary, ...]:
        """Return one summary per symbol, ordered by canonical symbol."""
        with self._database() as db:
            if db is None:
                return ()
            result = []
            try:
                for code, count, first, last, min_factor, max_factor, received in db.execute(
                    "SELECT symbol, COUNT(*), MIN(trade_date), MAX(trade_date), "
                    "MIN(adj_factor IS NOT NULL), MAX(adj_factor IS NOT NULL), MAX(received_at) "
                    "FROM personal_daily GROUP BY symbol ORDER BY symbol"
                ):
                    StockSymbol.parse(code)
                    if min_factor != max_factor:
                        raise ValueError("mixed factor availability in stored rows")
                    result.append(
                        PoolSummary(
                            code,
                            count,
                            date.fromisoformat(first),
                            date.fromisoformat(last),
                            bool(max_factor),
                            _receipt(datetime.fromisoformat(received)),
                        )
                    )
            except (TypeError, ValueError, ArithmeticError) as exc:
                raise DataValidationError("个人池数据库存在损坏或无效的摘要字段。") from exc
            return tuple(result)

    def read(self, symbol: str, cutoff: date | None = None) -> DailyHistory:
        """Read all rows through the optional inclusive economic-date cutoff."""
        code = str(StockSymbol.parse(symbol))
        if cutoff is not None:
            _check_date(cutoff)
        with self._database() as db:
            return DailyHistory(code, ()) if db is None else _decode_history(db, code, cutoff)

    def remove(self, symbol: str) -> int:
        """Remove only the selected symbol's daily rows and return the deleted count."""
        code = str(StockSymbol.parse(symbol))
        with self._database(write=True) as db:
            if db is None:
                return 0
            return db.execute("DELETE FROM personal_daily WHERE symbol=?", (code,)).rowcount

    def clear(self) -> int:
        """Delete the personal observations in one transaction, leaving the database file."""
        with self._database(write=True) as db:
            return 0 if db is None else db.execute("DELETE FROM personal_daily").rowcount
