"""In-memory, single-security terminal exports for retrospective personal screening."""

import csv
import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from io import StringIO

from quantpilot.data.contracts import OHLCVBar, StockSymbol
from quantpilot.errors import DataValidationError
from quantpilot.governance.temporal import AvailabilityBasis, AvailabilityEvidence
from quantpilot.indicators.precision import indicator_context
from quantpilot.screener.inputs import exchange_close
from quantpilot.screener.service import DailyHistory, ScreenDay, a_share_market

# The locked HTTP multipart parser keeps file parts up to 1 MiB in memory.
MAX_UPLOAD_MB = 1
_CODES = {"代码", "证券代码", "股票代码", "code", "stock_code", "symbol", "ts_code"}
_DATES = {"日期", "交易日期", "交易日", "date", "trade_date"}
_PRICES = {
    "收盘",
    "收盘价",
    "收盘(元)",
    "收盘价(元)",
    "收盘(元/股)",
    "收盘价(元/股)",
    "close",
    "close_cny",
    "close_cny_per_share",
}
_OHLC_PRICES = (
    ("开盘价", ("开盘", "开盘价"), "open"),
    ("最高价", ("最高", "最高价"), "high"),
    ("最低价", ("最低", "最低价"), "low"),
)
_VOLUMES = {
    "成交量": "",
    "volume": "",
    "vol": "",
    "成交量(股)": "股",
    "成交股数": "股",
    "volume_shares": "股",
    "vol_shares": "股",
    "volume(股)": "股",
    "volume(shares)": "股",
    "vol(shares)": "股",
    "成交量(手)": "手",
    "成交手数": "手",
    "volume_lots": "手",
    "vol_lots": "手",
    "volume(手)": "手",
    "volume(lots)": "手",
    "vol(lots)": "手",
}
_VOLUME_UNITS = {"股": "股", "share": "股", "shares": "股", "手": "手", "lot": "手", "lots": "手"}
_AMOUNTS = {
    "成交额": "",
    "成交金额": "",
    "amount": "",
    "成交额(元)": "元",
    "成交金额(元)": "元",
    "amount_cny": "元",
    "成交额(万元)": "万元",
    "成交金额(万元)": "万元",
    "amount_wan_cny": "万元",
    "成交额(亿元)": "亿元",
    "成交金额(亿元)": "亿元",
}
_SCALES = {"元": 0, "万元": 4, "亿元": 8}


def stock_code(value: str) -> str:
    """Preserve leading zeros and only use a market suffix when explicitly supplied."""
    code = value.strip().upper()
    if not re.fullmatch(r"[0-9]{6}(?:\.(?:SH|SZ|BJ))?", code):
        raise DataValidationError("请输入六位股票代码，可带 .SH、.SZ 或 .BJ 后缀。")
    return code


@dataclass(frozen=True, slots=True)
class TerminalHistory(DailyHistory):
    synthetic_example: bool
    last_import: AvailabilityEvidence

    def append(self, incoming: "TerminalHistory") -> "TerminalHistory":
        """Accept later observations and identical overlap. Never change the imported prefix."""
        if self.code != incoming.code or self.synthetic_example != incoming.synthetic_example:
            raise DataValidationError("证券标识或数据性质不同。请在新的浏览器会话中单独导入。")
        by_day = {r.trade_date: r for r in self.rows}
        latest = self.rows[-1].trade_date
        for row in incoming.rows:
            if row.trade_date <= latest and by_day.get(row.trade_date) != row:
                raise DataValidationError(
                    f"{row.trade_date} 与已导入历史冲突或属于回补。整份文件未追加。"
                    "如需单独研究修订版本，请在新标签页导入。"
                )
        added = tuple(r for r in incoming.rows if r.trade_date > latest)
        if not added:
            return self
        return TerminalHistory(
            self.code, self.rows + added, self.synthetic_example, incoming.last_import
        )


def _column(
    headers: list[str], names: set[str], label: str, *, required: bool = True
) -> int | None:
    matches = [i for i, name in enumerate(headers) if name in names]
    if len(matches) > 1:
        raise DataValidationError(f"有多列可表示{label}，请只保留一列。")
    if not matches and required:
        raise DataValidationError(f"缺少{label}列，或表头单位不受支持。")
    return matches[0] if matches else None


def _number(value: str, label: str, scale: int = 0) -> Decimal:
    if not re.fullmatch(r"[+]?[0-9]{1,34}(?:\.[0-9]{1,34})?", value):
        raise DataValidationError(f"{label}应为非负十进制数，请去掉分组逗号或核对缺失值。")
    # Shift the decimal point exactly, independent of the caller's arithmetic precision.
    return Decimal(f"{value}E{scale}")


def _adj_factor(value: str) -> Decimal:
    try:
        return Decimal(value, context=indicator_context())
    except InvalidOperation as exc:
        raise DataValidationError("复权因子 adj_factor 须为有限正十进制数。") from exc


def _date(value: str) -> date:
    if not re.fullmatch(r"[0-9]{8}|[0-9]{4}(-|/)[0-9]{2}\1[0-9]{2}", value):
        raise DataValidationError("日期格式须为 YYYY-MM-DD、YYYY/MM/DD 或 YYYYMMDD。")
    try:
        return date.fromisoformat(value.replace("/", "-"))
    except ValueError as exc:
        raise DataValidationError("日期无效，请核对年月日。") from exc


def _ohlc_columns(headers: list[str]) -> tuple[int, int, int] | None:
    indexes: list[int | None] = []
    present = False
    for label, names, english in _OHLC_PRICES:
        aliases = {name + unit for name in names for unit in ("", "(元)", "(元/股)")}
        aliases.update((english, f"{english}_cny", f"{english}_cny_per_share"))
        column = _column(headers, aliases, label, required=False)
        present |= column is not None or any(h.partition("(")[0] in names for h in headers)
        indexes.append(column)
    if not present:
        return None
    open_col, high_col, low_col = indexes
    if open_col is None or high_col is None or low_col is None:
        raise DataValidationError("OHLCV 须同时提供开盘价、最高价、最低价及收盘价（人民币元/股）。")
    return open_col, high_col, low_col


def _bar_symbol(code: str, expected: str) -> StockSymbol:
    declared = code if "." in code else expected
    market = a_share_market(code[:6])
    if "." in declared:
        symbol = StockSymbol.parse(declared)
        if market is not None and symbol.market is not market:
            raise DataValidationError("CSV 股票代码与市场后缀不一致。")
        return symbol
    if market is None:
        raise DataValidationError("无法核对 OHLCV 的交易所，请在股票代码中注明市场后缀。")
    return StockSymbol(code, market)


def _volume(value: str, label_unit: str, selected_unit: str, cell_unit: str | None) -> int:
    units = {u for u in (label_unit, selected_unit) if u}
    if cell_unit is not None:
        units.add(_VOLUME_UNITS.get(cell_unit.lower(), ""))
    if len(units) != 1 or "" in units:
        raise DataValidationError("成交量单位缺失、冲突或无效，请标明股或手。")
    volume = _number(value, "成交量", 2 if units.pop() == "手" else 0)
    shares = int(volume)
    if volume != shares:
        raise DataValidationError("成交量换算后必须为整数股。")
    return shares


def _amount(
    cells: list[str], column: int, label_unit: str, amount_unit: str, unit_col: int | None
) -> Decimal | None:
    units = {u for u in (label_unit, amount_unit) if u}
    if unit_col is not None:
        raw_unit = cells[unit_col]
        units.add("元" if raw_unit.upper() in {"CNY", "RMB", "人民币元"} else raw_unit)
    if len(units) != 1 or not units.issubset(_SCALES):
        raise DataValidationError("成交额单位缺失、冲突或无效。请核对表头、单位列及页面选择。")
    raw = cells[column]
    return None if raw in {"", "--"} else _number(raw, "成交额", _SCALES[units.pop()])


def read_terminal_csv(
    data: bytes,
    requested_code: str,
    received_at: datetime,
    *,
    amount_unit: str = "",
    volume_unit: str = "",
) -> TerminalHistory:
    """Read unadjusted CNY/share prices with optional OHLCV and a complete factor column."""
    expected = stock_code(requested_code)
    if len(data) > MAX_UPLOAD_MB * 1024 * 1024:
        raise DataValidationError(f"CSV 超过 {MAX_UPLOAD_MB} MB，请只导出这一只股票的日线。")
    if amount_unit and amount_unit not in _SCALES:
        raise DataValidationError("成交额单位须为人民币元、万元或亿元。")
    if volume_unit not in ("", "股", "手"):
        raise DataValidationError("成交量单位须为股或手。")
    try:
        content = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            content = data.decode("gb18030")
        except UnicodeDecodeError as exc:
            raise DataValidationError("无法识别文件编码，请另存为 UTF-8 CSV。") from exc
    evidence = AvailabilityEvidence(
        economic_date=None,
        published_at=None,
        first_visible_at=None,
        received_at=received_at,
        available_at=received_at,
        revision_at=None,
        revision_known_at=None,
        recorded_at=received_at,
        basis=AvailabilityBasis.IMPORT,
        evidence_ref=f"csv-sha256:{sha256(data).hexdigest()}",
    )
    reader = csv.reader(StringIO(content, newline=""), strict=True)
    try:
        raw_headers = next(reader, [])
        headers = [h.strip().lower().replace("（", "(").replace("）", ")") for h in raw_headers]
        code_col = _column(headers, _CODES, "股票代码")
        date_col = _column(headers, _DATES, "日期")
        price_col = _column(headers, _PRICES, "收盘价（人民币元/股）")
        factor_col = _column(headers, {"adj_factor", "复权因子"}, "复权因子", required=False)
        ohlc_cols = _ohlc_columns(headers)
        amount_col = _column(
            headers,
            set(_AMOUNTS),
            "成交额（请勿使用成交量）",
            required=ohlc_cols is None
            or any(h.partition("(")[0] in {"成交额", "成交金额", "amount"} for h in headers),
        )
        assert code_col is not None and date_col is not None
        assert price_col is not None
        volume_col = volume_unit_col = None
        if ohlc_cols is not None:
            volume_col = _column(headers, set(_VOLUMES), "成交量（股或手）")
            volume_unit_col = _column(
                headers, {"成交量单位", "volume_unit", "vol_unit"}, "成交量单位", required=False
            )
        unit_col = _column(
            headers, {"成交额单位", "金额单位", "amount_unit"}, "成交额单位", required=False
        )
        currency_col = _column(headers, {"币种", "货币", "currency"}, "币种", required=False)
        price_unit_col = _column(
            headers, {"收盘价单位", "价格单位", "price_unit"}, "价格单位", required=False
        )
        adjustment = _column(
            headers, {"复权", "复权方式", "adjustment"}, "复权方式", required=False
        )
        kind = _column(headers, {"数据性质"}, "数据性质", required=False)
        rows: dict[date, ScreenDay] = {}
        file_code = ""
        example = False
        for fields in reader:
            if not fields or (len(fields) == 1 and not fields[0].strip()):
                continue
            if len(fields) != len(headers):
                raise DataValidationError("列数与表头不同，请检查逗号和引号。")
            cells = [field.strip() for field in fields]
            code = stock_code(cells[code_col])
            if code[:6] != expected[:6] or (
                "." in expected and code != expected and (ohlc_cols is None or "." in code)
            ):
                raise DataValidationError(f"CSV 股票代码 {code} 与输入的 {expected} 不一致。")
            if file_code and code != file_code:
                raise DataValidationError("文件混有不同证券标识，请仅导出一只股票。")
            file_code = code
            if adjustment is not None and cells[adjustment].lower() not in {"不复权", "none"}:
                raise DataValidationError("请选择不复权日线重新导出。")
            if price_unit_col is not None and cells[price_unit_col].lower() not in {
                "元",
                "元/股",
                "人民币元/股",
                "cny",
                "cny/share",
            }:
                raise DataValidationError("收盘价单位必须为人民币元/股。")
            if currency_col is not None and cells[currency_col].upper() not in {
                "人民币",
                "CNY",
                "RMB",
            }:
                raise DataValidationError("币种须为人民币，请核对导出文件。")
            if kind is not None:
                if cells[kind] not in {"合成示例", "终端导出"}:
                    raise DataValidationError("数据性质须为合成示例或终端导出。")
                if rows and example != (cells[kind] == "合成示例"):
                    raise DataValidationError("同一文件不能混用不同数据性质。")
                example = cells[kind] == "合成示例"
            day = _date(cells[date_col])
            if exchange_close(day) > received_at:
                raise DataValidationError("交易日尚未收盘，请只导入已收盘日线。")
            if day in rows:
                raise DataValidationError(f"交易日期 {day} 重复，请核对后重新导出。")
            close = _number(cells[price_col], "收盘价")
            if close == 0:
                raise DataValidationError("收盘价必须大于零。")
            amount = None
            if amount_col is not None:
                amount = _amount(
                    cells, amount_col, _AMOUNTS[headers[amount_col]], amount_unit, unit_col
                )
            bar = None
            if ohlc_cols is not None and volume_col is not None:
                open_col, high_col, low_col = ohlc_cols
                bar = OHLCVBar(
                    _bar_symbol(code, expected),
                    day,
                    _number(cells[open_col], "开盘价"),
                    _number(cells[high_col], "最高价"),
                    _number(cells[low_col], "最低价"),
                    close,
                    _volume(
                        cells[volume_col],
                        _VOLUMES[headers[volume_col]],
                        volume_unit,
                        cells[volume_unit_col] if volume_unit_col is not None else None,
                    ),
                    amount,
                )
            factor = _adj_factor(cells[factor_col]) if factor_col is not None else None
            rows[day] = ScreenDay(day, close, amount, bar, factor)
    except (DataValidationError, csv.Error) as exc:
        raise DataValidationError(f"CSV 第 {reader.line_num or 1} 行：{exc}") from exc
    if not rows:
        raise DataValidationError("CSV 没有日线记录。请检查文件内容后重新导入。")
    history_code = expected if ohlc_cols is not None and "." in expected else file_code
    return TerminalHistory(history_code, tuple(rows[d] for d in sorted(rows)), example, evidence)
