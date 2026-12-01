"""Personal Tushare updates in the existing, localhost-only research workspace."""

from datetime import datetime
from decimal import Decimal, InvalidOperation
from threading import Lock

import streamlit as st

from quantpilot.errors import DataValidationError, QuantPilotError
from quantpilot.screener import tushare_daily
from quantpilot.screener.daily_schedule import DailySchedule
from quantpilot.screener.tushare_daily import BEIJING, TushareDaily, daily_symbol
from quantpilot.ui.mode import is_public_demo
from quantpilot.ui.personal_save import offer_save
from quantpilot.ui.terminal_csv import show_daily_result
from quantpilot.ui.watchlist import STATUS_LABELS, reason_text

# The local workbench shares one timer across the owner's browser sessions.
_TIMER_LOCK = Lock()
_TIMER: DailySchedule | None = None


def stop_tushare_schedule() -> None:
    """Cancel any local schedule when the public workbench runs."""
    global _TIMER
    with _TIMER_LOCK:
        if _TIMER is not None:
            _TIMER.stop()
            _TIMER = None


@st.fragment(run_every=30)
def _scheduled_results(timer: DailySchedule) -> None:
    if is_public_demo():
        stop_tushare_schedule()
        st.rerun()
        return
    state = timer.state
    if state is None:
        st.rerun()
        return
    st.write(f"自选池　{'、'.join(state.codes)}")
    st.caption(
        f"下次更新 {state.next_run:%Y-%m-%d %H:%M}（北京时间）　·　门槛 {state.threshold} 元"
    )
    if state.running:
        st.info("正在更新自选池…")
    if state.last_run:
        st.write(f"最近一轮　{state.last_run:%Y-%m-%d %H:%M}")
    for row in state.results:
        if row.decision is None:
            st.write(f"{row.code} · 不可判断 · {row.error}")
        else:
            decision = row.decision
            st.write(
                f"{row.code} · {STATUS_LABELS[decision.status]} · 行情日期 {row.latest} · "
                f"{reason_text(decision.reasons, row.count)}"
            )
    if st.button("停止自动刷新"):
        timer.stop()
        st.rerun()


def _schedule_panel(symbol: str, enabled: bool) -> None:
    global _TIMER
    with _TIMER_LOCK:
        if is_public_demo():
            return
        if _TIMER is None:
            _TIMER = DailySchedule(available=lambda: not is_public_demo())
        timer = _TIMER
    with st.expander("每天 18:00 自动刷新自选池", expanded=timer.state is not None):
        st.caption("使用北京时间。可关闭浏览器，研究台进程须保持运行。退出研究台后任务结束。")
        if timer.state is not None:
            _scheduled_results(timer)
            return
        if not enabled or not st.session_state.get("_ts_manual_ok"):
            st.info("启用真实行情并成功手动更新一只股票后，可开启定时更新。")
            return
        loaded = st.session_state.get("loaded_preset")
        default = "，".join(loaded.codes) if loaded else symbol
        with st.form("ts_schedule"):
            codes = st.text_input("定时自选池（最多 10 只）", value=default)
            threshold = st.text_input(
                "定时筛选门槛（元）", value=st.session_state.get("ts_min_amount", "1000")
            )
            start = st.form_submit_button("开启每日自动刷新")
        if start:
            try:
                timer.start(
                    codes,
                    Decimal(threshold.strip()),
                    manual_success=bool(st.session_state["_ts_manual_ok"]),
                )
            except InvalidOperation:
                st.error("成交额门槛须为有效数字。")
            except QuantPilotError as exc:
                st.error(str(exc))
            else:
                st.rerun()


def render_tushare() -> None:
    """Opening the page or changing parameters does not send an API request."""
    st.header("单股日线筛选")
    if is_public_demo():
        st.info("公开只读演示模式已禁用服务端凭证请求与定时刷新，请切换到离线演示或日线 CSV。")
        return
    code = st.text_input("股票代码", value="601398", key="ts_code")
    enabled = st.checkbox("启用本页真实行情请求，用于本人非商业查看", key="ts_enabled")
    clicked = st.button("更新行情", type="primary", disabled=not enabled)
    st.caption("Tushare Pro · 未复权日线 · 成交额由千元换算为元 · 默认在本机内存中查看")
    try:
        symbol = daily_symbol(code)
    except DataValidationError as exc:
        st.error(str(exc))
        _schedule_panel("", enabled)
        return
    if clicked and enabled:
        try:
            with st.spinner("正在读取日线…"):
                history = tushare_daily.refresh_daily(symbol, enabled=enabled, include_ohlcv=True)
            old: TushareDaily | None = st.session_state.get("_ts_history")
            if old is None or old.code != symbol:
                st.session_state.pop("ts_cutoff", None)
            st.session_state["_ts_history"] = history
            st.session_state.pop("_ts_error", None)
            st.session_state["_ts_manual_ok"] = True
        except QuantPilotError as exc:
            if isinstance(exc, tushare_daily.AccountError):
                st.session_state.pop("_ts_manual_ok", None)
            st.session_state["_ts_error"] = (symbol, str(exc))
    failure = st.session_state.get("_ts_error")
    current: TushareDaily | None = st.session_state.get("_ts_history")
    if failure and failure[0] == symbol:
        st.error(f"更新失败。{failure[1]}")
    elif current is None or current.code != symbol:
        st.info("尚未获取行情")
    else:
        last = current.rows[-1].trade_date
        instant = current.receipt.received_at.astimezone(BEIJING)
        today = datetime.now(BEIJING).date()
        if instant.date() < today:
            st.warning(f"上次查询在 {instant.date()}，请点击更新行情取得最新日线。")
        elif last < today:
            st.warning(f"今天尚无该股日线，最近返回 {last}。休市、停牌或尚未入库均可能出现此情况。")
        show_daily_result(current, "Tushare Pro · daily", "ts", receipt=current.receipt)
        offer_save(current, "tushare_daily", current.receipt.received_at)
        st.caption(
            f"本机接收 {instant:%Y-%m-%d %H:%M:%S}（北京时间）。历史指标按本次返回版本计算。"
        )
    _schedule_panel(symbol, enabled)
