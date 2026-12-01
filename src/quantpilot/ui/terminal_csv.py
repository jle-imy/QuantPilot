"""Personal single-stock screening from a user-supplied daily CSV in session memory."""

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, localcontext
from importlib.resources import files

import streamlit as st

from quantpilot.analysis_view import AnalysisSource, demo_source
from quantpilot.backtest.single_stock import CorporateAction
from quantpilot.data.contracts import DailyBarsRequest, DailyBarsResult, DateRange
from quantpilot.errors import DataValidationError, QuantPilotError
from quantpilot.governance.temporal import AvailabilityEvidence
from quantpilot.indicators.contracts import InputProvenance
from quantpilot.indicators.precision import indicator_context
from quantpilot.screener.service import WINDOW, DailyHistory, ScreenDay, ScreenStatus
from quantpilot.screener.single_stock_demo import corporate_action_demo
from quantpilot.screener.terminal_csv import (
    MAX_UPLOAD_MB,
    TerminalHistory,
    read_terminal_csv,
    stock_code,
)
from quantpilot.ui.charts import build_daily_trend
from quantpilot.ui.personal_save import offer_save
from quantpilot.ui.single_stock import show_single_stock
from quantpilot.ui.watchlist import STATUS_LABELS, reason_text


def render_demo() -> None:
    """Open a deterministic, fully synthetic single-stock history without network or files."""
    st.header("单股日线筛选")
    st.caption("合成演示 · 120 条人工日线，每两自然日一条。价格、量额与交易日期均用于演示。")
    if st.session_state.get("demo_case") == "除权送转对比":
        history, actions = corporate_action_demo()
        show_daily_result(
            history,
            "合成除权送转演示",
            "demo",
            synthetic=True,
            corporate_actions=actions,
        )
    else:
        _render_wave_demo()
    st.sidebar.radio("合成样本", ("波动样本", "除权送转对比"), key="demo_case")


def _render_wave_demo() -> None:
    demo = demo_source("wave").data
    rows = []
    with localcontext(indicator_context()):
        previous_close = demo.bars[0].open
        for bar in demo.bars:
            # Synthetic bars open at the previous close with average turnover at the midpoint.
            opening = previous_close
            bar = replace(
                bar,
                open=opening,
                high=max(opening, bar.high),
                low=min(opening, bar.low),
                amount=(opening + bar.close) * bar.volume / 2,
            )
            rows.append(ScreenDay(bar.trade_date, bar.close, bar.amount, bar))
            previous_close = bar.close
    show_daily_result(
        DailyHistory(str(demo.request.symbol), tuple(rows)),
        "内置合成演示",
        "demo",
        synthetic=True,
    )


def render_terminal_csv() -> None:
    """Import, validate and screen one export without storing market data on disk."""
    st.header("单股日线筛选")
    history: TerminalHistory | None = st.session_state.get("_csv_history")
    raw_code = st.text_input(
        "股票代码", value=history.code if history else "", placeholder="例如 601398", key="csv_code"
    )
    try:
        code = stock_code(raw_code) if raw_code.strip() else ""
    except DataValidationError as exc:
        st.error(str(exc))
        code = ""
    active = history if history and code in {history.code, history.code[:6]} else None
    if active is None:
        st.info("尚未导入行情")
    with st.form("terminal_import"):
        upload_col, unit_col, volume_col = st.columns([2, 1, 1])
        upload = upload_col.file_uploader(
            "导入日线 CSV",
            type="csv",
            key="csv_upload",
            max_upload_size=MAX_UPLOAD_MB,
            help="支持 UTF-8 和 GBK。可追加更新日期，重复日期须与已导入值一致。",
        )
        units = unit_col.selectbox(
            "成交额单位",
            ("按文件标注", "元", "万元", "亿元"),
            help="表头只有“成交额”且没有单位列时，按终端导出说明选择。",
        )
        volume_units = volume_col.selectbox(
            "成交量单位",
            ("按文件标注", "股", "手"),
            key="csv_volume_unit",
            help="表头为 volume、vol 或成交量时，按文件来源选择单位。每手 100 股。",
        )
        st.caption("请确认导出文件可用于本人本机研究和展示，日线为不复权，收盘价为人民币元/股。")
        submitted = st.form_submit_button("导入并筛选", type="primary")
    with st.expander("CSV 格式与合成示例"):
        st.code(
            "股票代码,日期,开盘价,最高价,最低价,收盘价,成交量(股),成交额(元),数据性质\n"
            "601398.SH,2026-03-02,10,10.20,9.80,10.10,500,5050,合成示例",
            language="text",
        )
        st.caption(
            "开高低收与成交量齐全即可看 K 线并回测。成交额可留空，量额筛选需要近 20 期成交额。"
        )
        st.caption("可附加 adj_factor 列供前复权分析。提供此列时，每个交易日须有有限正十进制因子。")
        st.code("股票代码,日期,收盘价(元/股),成交额(元)\n601398,2026-03-02,10,50", language="text")
        st.caption(
            "上行为合成格式示例。每个交易日一行，保留代码前导零。成交量（股或手）不能代替成交额。"
        )
        st.download_button(
            "下载 20 期四列筛选样例 CSV",
            files("quantpilot.ui").joinpath("601398-synthetic.csv").read_bytes(),
            file_name="601398-synthetic.csv",
            mime="text/csv",
            on_click="ignore",
        )
    if submitted:
        try:
            if not code or upload is None:
                raise DataValidationError("请填写股票代码并选择日线 CSV，再点击导入。")
            incoming = read_terminal_csv(
                upload.getvalue(),
                code,
                datetime.now(UTC),
                amount_unit="" if units == "按文件标注" else units,
                volume_unit="" if volume_units == "按文件标注" else volume_units,
            )
            if history is not None and history.code[:6] == incoming.code[:6]:
                active = history.append(incoming)
                receipts = dict(st.session_state["_csv_receipts"])
            else:
                active = incoming
                receipts = {}
                st.session_state.pop("csv_cutoff", None)
            for row in incoming.rows:
                receipts.setdefault(row.trade_date, incoming.last_import.received_at)
            st.session_state["_csv_receipts"] = receipts
            st.session_state["_csv_history"] = active
            st.session_state.pop("_csv_failure", None)
            # Redraw from the accepted history, including the empty-state message.
            st.rerun()
        except QuantPilotError as exc:
            st.session_state["_csv_failure"] = (code, str(exc))
    failure = st.session_state.get("_csv_failure")
    if failure and failure[0] == code:
        st.error(f"不可判断 · 导入失败。{failure[1]}")
        return
    if active is None:
        return
    show_daily_result(
        active,
        "合成示例" if active.synthetic_example else "手动导入",
        "csv",
        synthetic=active.synthetic_example,
        receipt=active.last_import,
    )
    instant = active.last_import.received_at.astimezone(timezone(timedelta(hours=8)))
    st.caption(
        f"最近新增日线的导入时间 {instant:%Y-%m-%d %H:%M:%S}（北京时间）。"
        "历史查询按本次会话中的导出数据回看，历史当天是否已收到这些数据未知。"
    )
    offer_save(
        active, "csv_import", active.last_import.received_at, st.session_state["_csv_receipts"]
    )


def show_daily_result(
    history: DailyHistory,
    origin: str,
    prefix: str,
    *,
    synthetic: bool = False,
    receipt: AvailabilityEvidence | None = None,
    corporate_actions: tuple[CorporateAction, ...] = (),
) -> None:
    """Render the same economic-date query and rule for each personal data source."""
    last = history.rows[-1].trade_date
    cutoff_key, amount_key = f"{prefix}_cutoff", f"{prefix}_min_amount"
    saved = st.session_state.get(f"_{prefix}_query")
    if saved and saved[0] == history.code:
        st.session_state.setdefault(cutoff_key, saved[1])
        st.session_state.setdefault(amount_key, saved[2])
    if st.session_state.get(cutoff_key) and st.session_state[cutoff_key] > last:
        st.session_state[cutoff_key] = None
    st.sidebar.subheader("单股筛选条件")
    selected = st.sidebar.date_input(
        "历史截止日期",
        value=None,
        min_value=min(date(1900, 1, 1), history.rows[0].trade_date),
        max_value=last,
        key=cutoff_key,
        help="留空使用已取得的最新日线。选定日期后只取当日及以前的观测。",
    )
    st.session_state.setdefault(amount_key, "1000")
    threshold_text = st.sidebar.text_input("成交额中位数门槛（元）", key=amount_key)
    st.session_state[f"_{prefix}_query"] = (history.code, selected, threshold_text)
    try:
        threshold = Decimal(threshold_text.strip())
        if not threshold.is_finite() or threshold < 0:
            raise InvalidOperation
    except InvalidOperation:
        st.error("成交额中位数门槛须为有限非负数，单位为人民币元。")
        return
    cutoff = selected if isinstance(selected, date) else last
    day, count, result = history.screen(cutoff, threshold)
    st.subheader(f"{history.code} · {STATUS_LABELS[result.status]}")
    st.caption(f"{origin} · 截止 {cutoff} · 数据最新日期 {day or '无'} · 窗口 {count}/{WINDOW} 期")
    for col, label, value in zip(
        st.columns(4),
        ("收盘价（元/股）", "MA20（元/股）", "20 期成交额中位数（元）", "筛选门槛（元）"),
        (result.close, result.sma20, result.median_amount_cny, threshold_text.strip()),
        strict=True,
    ):
        col.metric(label, format(value, "f") if isinstance(value, Decimal) else value or "—")
    reason = reason_text(result.reasons, count) if day else "截止日期及以前没有日线记录"
    if result.status is ScreenStatus.SELECTED:
        st.success(reason)
    else:
        st.info(reason)
    st.caption("入选须同时满足：收盘价 > MA20，且最近 20 期成交额中位数 ≥ 门槛。")
    if day is None:
        return
    display_count = st.radio(
        "走势图显示范围（最近观测数）",
        (20, 60, 120),
        index=1,
        horizontal=True,
        key=f"{prefix}_trend_count",
    )
    observed = tuple(row for row in history.rows if row.trade_date <= day)
    bars = tuple(row.bar for row in observed if row.bar is not None)
    if len(bars) == len(observed):
        first = bars[0].trade_date
        request = DailyBarsRequest(bars[0].symbol, DateRange(first, day))
        # For appended CSVs the receipt identifies the latest import, not the complete series.
        revision = "synthetic-single-stock-v1" if synthetic else None
        if corporate_actions:
            revision = "synthetic-single-stock-action-v1"
        provenance = InputProvenance(
            revision=receipt.evidence_ref if receipt else revision,
            observed_at=receipt.received_at.astimezone(UTC) if receipt else None,
        )
        adj_factors = tuple(row.adj_factor for row in observed if row.adj_factor is not None)
        events = tuple(action for action in corporate_actions if first <= action.ex_date <= day)
        for event in events:
            st.caption(
                f"{event.ex_date} 除权，每股旧股变为 {event.split_ratio} 股，"
                f"每股旧股派发现金 {event.cash_dividend_per_share} 元。"
            )
        show_single_stock(
            AnalysisSource(DailyBarsResult(request, bars, origin, synthetic), provenance),
            display_count,
            adj_factors=adj_factors or None,
            corporate_actions=events,
        )
        return
    st.caption("这段历史缺少完整的开高低收或成交量，仅显示收盘走势与筛选结果。")
    try:
        figure = build_daily_trend(history, day, display_count)
    except QuantPilotError as exc:
        st.warning(f"走势图无法显示：{exc}")
    else:
        st.plotly_chart(
            figure,
            width="stretch",
            theme=None,
            key=f"{prefix}_daily_trend",
            config={"displaylogo": False, "modeBarButtonsToRemove": ["toImage"]},
        )
