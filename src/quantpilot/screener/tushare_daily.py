"""One explicitly requested official Tushare daily response, held in memory only."""

import json
import os
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal, DecimalException
from hashlib import sha256
from http.client import HTTPException, HTTPSConnection

from quantpilot.data.contracts import OHLCVBar, StockSymbol
from quantpilot.errors import DataFetchError, DataValidationError
from quantpilot.governance.temporal import AvailabilityBasis, AvailabilityEvidence
from quantpilot.screener.inputs import exchange_close
from quantpilot.screener.service import DailyHistory, ScreenDay, a_share_market

BEIJING = timezone(timedelta(hours=8))
_FIELDS = ("ts_code", "trade_date", "close", "amount")
_OHLCV_FIELDS = ("ts_code", "trade_date", "open", "high", "low", "close", "vol", "amount")
_MAX_BYTES = 256 * 1024


def daily_symbol(value: str) -> str:
    """Resolve supported A-share prefixes, rejecting contradictory explicit exchanges."""
    match = re.fullmatch(r"([0-9]{6})(?:\.(SH|SZ|BJ))?", value.strip().upper())
    if match:
        digits, suffix = match.groups()
        market = a_share_market(digits)
        if market is not None and suffix in (None, market):
            return str(StockSymbol(digits, market))
    raise DataValidationError("请输入有效的 A 股代码，如 601398 或 601398.SH，并核对市场后缀。")


@dataclass(frozen=True, slots=True)
class TushareDaily(DailyHistory):
    receipt: AvailabilityEvidence


class AccountError(DataFetchError):
    """Credentials or a shared account limit prevent further requests this run."""


def _post(body: bytes) -> bytes:
    # A fixed TLS origin, no redirects and no request-body debug output.
    conn = HTTPSConnection("api.tushare.pro", timeout=12)
    conn.set_debuglevel(0)
    try:
        conn.request(
            "POST", "/", body, {"Content-Type": "application/json", "Accept": "application/json"}
        )
        response = conn.getresponse()
        if response.status != 200:
            message = {401: "Token 无效。", 403: "权限不足。", 429: "调用过于频繁，请稍后再试。"}
            if response.status in message:
                raise AccountError(message[response.status])
            raise DataFetchError("行情服务暂时不可用，请稍后再试。")
        raw = response.read(_MAX_BYTES + 1)
        if len(raw) > _MAX_BYTES:
            raise DataFetchError("行情响应超过单股日线范围。")
        return raw
    except (OSError, HTTPException) as exc:
        raise DataFetchError("无法连接 Tushare，请检查网络或稍后再试。") from exc
    finally:
        conn.close()


def _api_error(code: int, msg: object) -> DataFetchError:
    # Match categories only. Provider messages can contain the supplied credential.
    detail = msg.lower() if isinstance(msg, str) else ""
    if any(word in detail for word in ("频率", "频次", "每分钟", "每小时", "每天最多", "too many")):
        return AccountError("调用过于频繁，请稍后再试。")
    if "token" in detail and any(
        s in detail for s in ("无效", "不对", "错误", "过期", "invalid", "失效")
    ):
        return AccountError("Token 无效，请重新配置后启动研究台。")
    if code == 2002 or "权限" in detail or "积分" in detail:
        return AccountError("权限不足，请核对账号的 daily 接口权限和有效期。")
    return DataFetchError("Tushare 未完成查询，请稍后再试。")


def _number(value: object, field: str, power: int = 0) -> Decimal:
    if type(value) not in (int, Decimal):
        raise DataValidationError(f"{field}缺失或数值格式无效。")
    number = Decimal(str(value))
    if not number.is_finite() or number < 0 or not -32 <= number.adjusted() <= 32:
        raise DataValidationError(f"{field}超出日线数值范围。")
    parts = number.as_tuple()
    if not isinstance(parts.exponent, int) or len(parts.digits) > 64:
        raise DataValidationError(f"{field}精度异常。")
    return Decimal((parts.sign, parts.digits, parts.exponent + power))


def _decode(
    raw: bytes, symbol: str, start: date, end: date, *, include_ohlcv: bool = False
) -> tuple[ScreenDay, ...]:
    try:
        reply = json.loads(raw, parse_float=Decimal)
    except (ValueError, DecimalException, RecursionError) as exc:
        raise DataValidationError("行情服务返回了无法解析的数据。") from exc
    if not isinstance(reply, dict) or type(reply.get("code")) is not int:
        raise DataValidationError("行情响应缺少有效状态码。")
    if reply["code"] != 0:
        raise _api_error(reply["code"], reply.get("msg"))
    data = reply.get("data")
    if not isinstance(data, dict):
        raise DataValidationError("行情响应缺少日线数据。")
    fields, items = data.get("fields"), data.get("items")
    if not isinstance(fields, list):
        raise DataValidationError("行情字段不完整，须含股票代码、日期、收盘价和成交额。")
    complete = (
        include_ohlcv
        and len(fields) == len(_OHLCV_FIELDS)
        and all(f in fields for f in _OHLCV_FIELDS)
    )
    if not complete and (len(fields) != len(_FIELDS) or not all(f in fields for f in _FIELDS)):
        raise DataValidationError(
            "行情字段不完整，须为完整 OHLCV 或仅含代码、日期、收盘价和成交额。"
        )
    if not isinstance(items, list) or len(items) > (end - start).days + 1:
        raise DataValidationError("日线记录格式或数量异常。")
    if not items:
        raise DataFetchError("查询区间没有返回可核对的日线。请核对代码、上市日期或停牌情况。")
    stock = StockSymbol.parse(symbol) if complete else None
    columns = {name: fields.index(name) for name in (_OHLCV_FIELDS if complete else _FIELDS)}
    rows: dict[date, ScreenDay] = {}
    for item in items:
        if not isinstance(item, list) or len(item) != len(fields):
            raise DataValidationError("日线记录列数与表头不一致。")
        identity, stamp, close, amount = (item[columns[name]] for name in _FIELDS)
        if identity != symbol:
            raise DataValidationError("返回证券与请求代码不一致，本次结果已拒绝。")
        if not isinstance(stamp, str) or not re.fullmatch(r"[0-9]{8}", stamp):
            raise DataValidationError("行情交易日期格式不正确。")
        try:
            day = date.fromisoformat(stamp)
        except ValueError as exc:
            raise DataValidationError("行情交易日期无效。") from exc
        if day in rows or not start <= day <= end:
            raise DataValidationError("行情交易日期重复或超出请求区间。")
        price = _number(close, "收盘价")
        if not price:
            raise DataValidationError("收盘价必须大于零。")
        turnover = None if amount is None else _number(amount, "成交额", 3)
        bar = None
        if stock is not None:
            volume = _number(item[columns["vol"]], "成交量", 2)
            shares = int(volume)
            if volume != shares:
                raise DataValidationError("成交量以手换算后必须为整数股。")
            bar = OHLCVBar(
                stock,
                day,
                _number(item[columns["open"]], "开盘价"),
                _number(item[columns["high"]], "最高价"),
                _number(item[columns["low"]], "最低价"),
                price,
                shares,
                turnover,
            )
        rows[day] = ScreenDay(day, price, turnover, bar)
    return tuple(rows[d] for d in sorted(rows))


def latest_closed_date() -> date:
    """Last closed calendar date in Beijing, without assuming a holiday calendar."""
    now = datetime.now(BEIJING)
    return now.date() if now >= exchange_close(now.date()) else now.date() - timedelta(days=1)


def refresh_daily(
    code: str,
    *,
    enabled: bool,
    include_ohlcv: bool = False,
    start_date: date | None = None,
    end_date: date | None = None,
) -> TushareDaily:
    """Fetch at most one bounded range after affirmative opt-in; never cache or retry."""
    if enabled is not True:
        raise DataFetchError("请先启用真实行情请求。")
    symbol = daily_symbol(code)
    token = os.environ.get("TUSHARE_TOKEN", "").strip()
    if not token:
        raise AccountError("尚未配置 Token。请运行配置脚本后重新启动研究台。")
    latest = latest_closed_date()
    end = latest if end_date is None else end_date
    if type(end) is not date or end > latest:
        raise DataValidationError("查询末日须为已收盘的日期。")
    start = end - timedelta(days=730) if start_date is None else start_date
    if type(start) is not date or not 0 <= (end - start).days <= 730:
        raise DataValidationError("日线查询须提供正序且不超过 731 天的闭区间。")
    raw = _post(
        json.dumps(
            {
                "api_name": "daily",
                "token": token,
                "fields": ",".join(_OHLCV_FIELDS if include_ohlcv else _FIELDS),
                "params": {
                    "ts_code": symbol,
                    "start_date": start.strftime("%Y%m%d"),
                    "end_date": end.strftime("%Y%m%d"),
                },
            }
        ).encode("utf-8")
    )
    received = datetime.now(UTC)
    rows = _decode(raw, symbol, start, end, include_ohlcv=include_ohlcv)
    evidence = AvailabilityEvidence(
        economic_date=None,
        published_at=None,
        first_visible_at=None,
        received_at=received,
        available_at=datetime.now(UTC),
        revision_at=None,
        revision_known_at=None,
        recorded_at=received,
        basis=AvailabilityBasis.RECEIPT,
        evidence_ref=f"tushare:daily:sha256:{sha256(raw).hexdigest()}",
    )
    return TushareDaily(symbol, rows, evidence)
