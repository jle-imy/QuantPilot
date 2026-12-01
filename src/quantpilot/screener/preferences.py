"""Local, transactional storage for named screening parameters only."""

import json
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from quantpilot.errors import DataValidationError
from quantpilot.screener.inputs import exchange_close


@dataclass(frozen=True)
class WatchlistPreset:
    name: str
    codes: tuple[str, ...]
    day: date
    cutoff: datetime
    threshold: Decimal

    def __post_init__(self) -> None:
        if not self.name.strip() or self.name != self.name.strip() or len(self.name) > 80:
            raise DataValidationError("名称须为 1 至 80 个字符，首尾不能是空白。")
        if (
            not self.codes
            or len(set(self.codes)) != len(self.codes)
            or any(not re.fullmatch(r"[0-9]{6}(?:\.(?:SZ|SH|BJ))?", code) for code in self.codes)
        ):
            raise DataValidationError("请提供有效且去重的代码。")
        if self.cutoff.utcoffset() is None or self.cutoff < exchange_close(self.day):
            raise DataValidationError("截止时点须带时区且在当日收盘后。")
        if not self.threshold.is_finite() or self.threshold < 0:
            raise DataValidationError("门槛须为有限非负数。")

    def fields(self) -> tuple[str, ...]:
        return (
            self.name,
            json.dumps(self.codes),
            self.day.isoformat(),
            self.cutoff.isoformat(),
            str(self.threshold),
        )


_COLUMNS = "name, codes, screen_date, cutoff, threshold"


def load_presets(path: Path) -> tuple[WatchlistPreset, ...]:
    """Read the explicit preferences file without creating any directory or database."""
    if not path.exists():
        return ()
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            rows = db.execute(f"SELECT {_COLUMNS} FROM watchlists ORDER BY name").fetchall()
        presets = []
        for name, codes, day, cutoff, threshold in rows:
            decoded = json.loads(codes)
            if not isinstance(decoded, list) or any(not isinstance(c, str) for c in decoded):
                raise ValueError("invalid code list")
            presets.append(
                WatchlistPreset(
                    name,
                    tuple(decoded),
                    date.fromisoformat(day),
                    datetime.fromisoformat(cutoff),
                    Decimal(threshold),
                )
            )
        return tuple(presets)
    except (sqlite3.Error, ValueError, TypeError, ArithmeticError, DataValidationError) as exc:
        raise DataValidationError("自选池文件无法读取或格式无效。") from exc


def save_preset(path: Path, preset: WatchlistPreset, previous: WatchlistPreset | None) -> None:
    """Create or replace exactly the previously loaded definition inside a transaction."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            "CREATE TABLE IF NOT EXISTS watchlists (name TEXT PRIMARY KEY, codes TEXT "
            "NOT NULL, screen_date TEXT NOT NULL, cutoff TEXT NOT NULL, threshold TEXT NOT NULL)"
        )
        row = db.execute(
            f"SELECT {_COLUMNS} FROM watchlists WHERE name=?", (preset.name,)
        ).fetchone()
        if row != (None if previous is None else previous.fields()):
            raise DataValidationError("同名自选池已有变化，请重新载入后保存。")
        db.execute("INSERT OR REPLACE INTO watchlists VALUES (?, ?, ?, ?, ?)", preset.fields())
