"""One explicitly requested incremental update of up to thirty local holdings."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta

from quantpilot.errors import DataValidationError, QuantPilotError
from quantpilot.screener import tushare_daily
from quantpilot.screener.personal_store import PersonalPoolStore, PoolSummary
from quantpilot.screener.service import DailyHistory, ScreenDay

MAX_SYNC_SYMBOLS = 30


@dataclass(frozen=True, slots=True)
class SyncResult:
    symbol: str
    status: str
    added: int = 0
    detail: str = ""


def _update_symbol(store: PersonalPoolStore, summary: PoolSummary, end: date) -> SyncResult:
    if summary.last_date >= end:
        return SyncResult(summary.symbol, "已是最新")
    if summary.has_adj_factor:
        return SyncResult(summary.symbol, "已跳过", detail="daily 缺少复权因子，请追加同口径 CSV。")
    start = summary.last_date + timedelta(days=1)
    rows: list[ScreenDay] = []
    receipts: dict[date, datetime] = {}
    while start <= end:
        stop = start + timedelta(days=min(730, (end - start).days))
        history = tushare_daily.refresh_daily(
            summary.symbol, enabled=True, include_ohlcv=True, start_date=start, end_date=stop
        )
        rows.extend(history.rows)
        receipts.update((r.trade_date, history.receipt.received_at) for r in history.rows)
        start = stop + timedelta(days=1)
    added = store.append(
        DailyHistory(summary.symbol, tuple(rows)),
        "tushare_daily",
        max(receipts.values()),
        receipts=receipts,
        expected_last_date=summary.last_date,
    )
    return SyncResult(summary.symbol, "已同步", added)


def synchronize_pool(
    store: PersonalPoolStore, symbols: tuple[str, ...], *, enabled: bool
) -> tuple[SyncResult, ...]:
    """Append complete batches atomically per stock. Stop requests on account-wide limits."""
    if enabled is not True:
        raise DataValidationError("请先显式启用 Tushare 增量请求。")
    if not 1 <= len(symbols) <= MAX_SYNC_SYMBOLS or len(set(symbols)) != len(symbols):
        raise DataValidationError("每轮请选择 1 至 30 只不同的股票。")
    summaries = {s.symbol: s for s in store.summaries()}
    if any(symbol not in summaries for symbol in symbols):
        raise DataValidationError("所选证券已不在本机池内，请重新选择。")
    end = tushare_daily.latest_closed_date()
    # Weekends cannot advance a Friday close. Exchange holidays still need provider evidence.
    if end.weekday() >= 5:
        end -= timedelta(days=end.weekday() - 4)
    results = []
    for i, symbol in enumerate(symbols):
        try:
            results.append(_update_symbol(store, summaries[symbol], end))
        except tushare_daily.AccountError as exc:
            results.append(SyncResult(symbol, "失败", detail=str(exc)))
            results.extend(
                SyncResult(code, "未请求", detail="账号受限，本轮停止请求。")
                for code in symbols[i + 1 :]
            )
            break
        except QuantPilotError as exc:
            results.append(SyncResult(symbol, "失败", detail=str(exc)))
    return tuple(results)
