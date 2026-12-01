"""Read-only, local Streamlit research workspace with explicit source boundaries."""

import os
from datetime import date
from pathlib import Path

import streamlit as st

from quantpilot.analysis_view import (
    AnalysisSession,
    AnalysisSource,
    AnalysisView,
    demo_source,
    read_cache_source,
)
from quantpilot.data.cache.bindings import akshare_identity, synthetic_identity
from quantpilot.data.cache.models import CacheState
from quantpilot.data.contracts import DailyBarsRequest, DateRange, StockSymbol
from quantpilot.errors import QuantPilotError
from quantpilot.ui.charts import build_charts, detail_rows
from quantpilot.ui.indicator_settings import indicator_parameters
from quantpilot.ui.mode import is_public_demo
from quantpilot.ui.personal_pool import render_personal_pool, render_universe
from quantpilot.ui.rotation import render_rotation
from quantpilot.ui.screen_review import render_review
from quantpilot.ui.terminal_csv import render_demo, render_terminal_csv
from quantpilot.ui.tushare import render_tushare, stop_tushare_schedule
from quantpilot.ui.watchlist import render_watchlist

_START = "2024-01-01"
_END = "2024-08-26"


def _range(start: str, end: str) -> DateRange:
    try:
        first, last = date.fromisoformat(start), date.fromisoformat(end)
        if first.isoformat() != start or last.isoformat() != end:
            raise ValueError("noncanonical date")
        return DateRange(first, last)
    except ValueError as exc:
        raise ValueError("日期须为 YYYY-MM-DD，且开始日期不能晚于结束日期。") from exc


def _source(mode: str, history: DateRange | None) -> AnalysisSource | None:
    if mode == "Synthetic Demo Mode":
        sample = st.sidebar.selectbox("合成样本", ["wave", "trend", "flat"], key="demo_sample")
        return demo_source(sample, history) if history is not None else None
    if is_public_demo():
        st.info("公开只读演示模式不允许读取服务端本地路径，请使用 Synthetic Demo Mode。")
        return None
    root_text = st.sidebar.text_input("现有缓存根目录（绝对路径）", key="cache_root")
    provider = st.sidebar.selectbox(
        "缓存来源", ["synthetic-fixture", "akshare-eastmoney"], key="cache_provider"
    )
    symbol = st.sidebar.text_input("证券 CODE.MARKET", "600000.SH", key="cache_symbol")
    allow_stale = st.sidebar.checkbox("允许读取过期缓存", key="allow_stale")
    st.sidebar.caption("仅精确请求区间 · 复权 NONE · 只读；不会获取或刷新行情。")
    if provider == "akshare-eastmoney" and not st.sidebar.checkbox(
        "我已确认现有缓存的适用使用条件", key="cache_terms"
    ):
        st.info("读取 AKShare 现有缓存前，请明确确认其适用使用条件。")
        return None
    if not root_text.strip():
        st.info("请输入现有缓存的明确根目录；不会扫描目录或创建文件。")
        return None
    root = Path(root_text)
    if not root.is_absolute():
        raise ValueError("缓存根目录必须是明确的绝对路径。")
    if history is None:
        return None
    request = DailyBarsRequest(StockSymbol.parse(symbol), history)
    identity = (
        synthetic_identity(request)
        if provider == "synthetic-fixture"
        else akshare_identity(request)
    )
    loaded = read_cache_source(root, identity, allow_stale=allow_stale)
    label = f"缓存状态 {loaded.state.value.upper()}：{loaded.message}"
    if loaded.state in (CacheState.CORRUPT, CacheState.INCOMPATIBLE, CacheState.UNAVAILABLE):
        st.error(label)
    elif loaded.state is CacheState.STALE:
        st.warning(label + "；观测时间仅描述缓存新鲜度，不证明历史可得性。")
    elif loaded.source is None:
        st.info(label)
    return loaded.source


def _metadata(view: AnalysisView) -> None:
    source = view.source
    data = source.data
    request = data.request
    state = source.cache_state.value.upper() if source.cache_state else "DEMO"
    st.caption(
        f"来源 {data.provider} · 证券 {request.symbol} · "
        f"{'合成数据 / 非真实行情' if data.is_synthetic else '现有缓存行情'} · "
        f"复权 {request.adjustment.value.upper()} · {len(data.bars)} 条观测 · 状态 {state}"
    )
    st.caption(
        f"请求 {request.date_range.start} — {request.date_range.end} · "
        f"实际 {view.quality.first_date or '无'} — {view.quality.last_date or '无'} · "
        f"质量提示 {len(view.quality.warnings)} 项 / 未知 {len(view.quality.unknowns)} 项"
    )
    st.caption(
        f"observed_at：{source.provenance.observed_at or '未知'} · "
        f"复权快照：{data.adjustment_as_of or '不适用（NONE）'} · "
        "观测时间不证明历史可得性"
    )
    if data.is_synthetic:
        if source.cache_state is None:
            st.info(
                "Synthetic Demo Mode：仅用于验证研究流程；演示标识不代表真实证券。"
                "每两自然日一条，并非交易日历。"
            )
        else:
            st.info("合成缓存：非真实行情，仅用于验证研究流程。")


def _notes(view: AnalysisView, display: DateRange) -> None:
    with st.expander("原始 Decimal 与指标明细"):
        st.caption("价格单位 元/股；成交量 股；成交额 元。原文保留精度，空值表示尚未定义。")
        st.dataframe(detail_rows(view, display_range=display), hide_index=True)
    with st.expander("参数、公式与初始化规则"):
        for result in view.indicators:
            st.write(f"{result.request.name.value.upper()}：{result.request.parameters}")
            st.caption(
                f"price_field={result.request.price_field.value} · "
                f"calculation_version={result.request.calculation_version} · "
                f"precision_policy={result.request.precision_policy}"
            )
        st.write(
            "所有指标使用 close，窗口按观测记录计数，不填日期缺口。MA 为窗口均值；"
            "EMA α=2/(n+1)，first 从首值开始，sma 从首个完整窗口均值开始。"
            "MACD DIF=快EMA−慢EMA，柱值=DIF−Signal，不乘2。"
            "Wilder RSI 前 period 条未定义，先用 n 个价差均值，再以 1/n 递推；"
            "只有上涨时100，只有下跌时0，全平为50（本项目约定）。"
            "RSI 30/70 仅为参考线，不输出买卖信号。"
        )
        st.caption("显示范围仅裁剪完整历史结果；改变计算历史起点可能改变初始化和指标。")
    with st.expander("质量、溯源与未知项"):
        provenance = view.source.provenance
        st.write(f"输入 SHA-256：{view.indicators[0].input_metadata.input_hash}")
        st.write(f"缓存内容 SHA-256：{provenance.source_content_hash or '未知'}")
        st.write(f"revision：{provenance.revision or '未知'}")
        st.write(f"observed_at：{provenance.observed_at or '未知'}")
        for warning in view.quality.warnings:
            st.warning(f"{warning.code}：{warning.message}")
        for unknown in view.quality.unknowns:
            st.write(unknown)
        st.caption(
            "交易日历、停牌、上市状态和区间完整性未核实；无独立权威交叉核验。"
            "观测时间不证明历史可得性；SHA-256 不证明来源真实或使用授权。"
        )


def _default_daily_source() -> str:
    if is_public_demo():
        return "离线演示（免 Token）"
    return "Tushare Pro" if os.environ.get("TUSHARE_TOKEN", "").strip() else "离线演示（免 Token）"


def main() -> None:
    """Render one explicit, read-only snapshot without fetching or persisting market data."""
    st.set_page_config(page_title="QuantPilot · 本地研究台", layout="wide")
    public_demo = is_public_demo()
    if public_demo:
        stop_tushare_schedule()
    if st.session_state.get("_public_demo", False) != public_demo:
        st.session_state.clear()
    st.session_state["_public_demo"] = public_demo
    st.set_option("client.toolbarMode", "minimal")
    st.markdown(
        "<style>.stApp{background:#f7f9fa;color:#172b35}"
        "[data-testid=stSidebar]{background:#eef3f4}"
        "[data-testid=stMainBlockContainer]{padding-top:2rem}"
        "h1{font-size:1.8rem!important}h2,h3{font-size:1.15rem!important}</style>",
        unsafe_allow_html=True,
    )
    st.title("QuantPilot / 本地研究台")
    st.caption("日线观测 · 技术指标 · 可追溯计算")
    st.session_state.pop("_analysis_view", None)
    page = st.sidebar.radio(
        "研究台功能",
        ("单股日线筛选", "行情图表", "自选股筛选", "筛选复盘", "组合选股与轮动回测"),
        key="workspace_page",
    )
    previous_page = st.session_state.get("_last_page")
    st.session_state["_last_page"] = page
    if page == "单股日线筛选":
        st.session_state.setdefault(
            "daily_source", st.session_state.get("_daily_source", _default_daily_source())
        )
        daily_source = st.radio(
            "行情来源",
            ("离线演示（免 Token）", "Tushare Pro", "日线 CSV"),
            horizontal=True,
            key="daily_source",
        )
        st.session_state["_daily_source"] = daily_source
        if daily_source == "Tushare Pro":
            render_tushare()
        elif daily_source == "离线演示（免 Token）":
            render_demo()
        else:
            render_terminal_csv()
        return
    if page == "自选股筛选":
        pool_source = st.radio(
            "股票池来源",
            ("内置 6 股时点演示", "内置 20 股多风格样本池", "本机私有股票池 SQLite"),
            horizontal=True,
            key="watch_source",
        )
        if pool_source == "内置 20 股多风格样本池":
            render_universe()
            return
        if pool_source == "本机私有股票池 SQLite":
            render_personal_pool()
            return
        # Widget keys disappear when their page is unmounted. Keep the draft in a
        # separate session value and rehydrate it before creating the widgets.
        if previous_page != page:
            st.session_state.update(st.session_state.get("_watch_draft", {}))
        render_watchlist()
        fields = (
            "watch_fixture",
            "watch_symbols",
            "watch_date",
            "watch_cutoff",
            "watch_threshold",
            "watch_filter",
            "watch_detail_tab",
        )
        st.session_state["_watch_draft"] = {
            k: st.session_state[k] for k in fields if k in st.session_state
        }
        return
    if page == "筛选复盘":
        render_review()
        return
    if page == "组合选股与轮动回测":
        render_rotation()
        return
    mode = st.sidebar.selectbox(
        "数据来源", ["Synthetic Demo Mode", "现有本地缓存（只读）"], key="source_mode"
    )
    st.sidebar.subheader("计算历史 / 精确请求区间")
    start = st.sidebar.text_input("历史开始日期", _START, key="history_start")
    end = st.sidebar.text_input("历史结束日期", _END, key="history_end")
    try:
        history: DateRange | None = None
        input_error: str | None = None
        try:
            history = _range(start, end)
        except ValueError as exc:
            input_error = str(exc)
        try:
            source = _source(mode, history)
        except (QuantPilotError, ValueError, OSError) as exc:
            source = None
            input_error = str(exc)
        requests = indicator_parameters()
        st.sidebar.subheader("显示叠加")
        show_ma = st.sidebar.checkbox("显示 MA", True, key="show_ma")
        show_ema = st.sidebar.checkbox("显示 EMA", True, key="show_ema")
        if input_error is not None:
            st.error(f"无法展示当前输入：{input_error}")
            return
        if source is None or requests is None or history is None:
            return
        session = st.session_state.get("_analysis_session")
        if not isinstance(session, AnalysisSession):
            session = AnalysisSession()
            st.session_state["_analysis_session"] = session
        view = session.resolve(source, requests)
        _metadata(view)
        display_identity = (source.data.request, source.data.provider)
        if (
            st.session_state.get("_display_identity") != display_identity
            or "display_start" not in st.session_state
            or "display_end" not in st.session_state
        ):
            st.session_state["display_start"] = history.start.isoformat()
            st.session_state["display_end"] = history.end.isoformat()
            st.session_state["_display_identity"] = display_identity
        with st.container(horizontal=True):
            display_start = st.text_input("显示开始日期", key="display_start")
            display_end = st.text_input("显示结束日期", key="display_end")
        display = _range(display_start, display_end)
        if not source.data.bars:
            st.info("当前完整计算历史没有观测记录，以下图表与明细为空。")
        elif not any(display.start <= bar.trade_date <= display.end for bar in source.data.bars):
            st.info("当前显示范围没有观测记录；完整计算历史保留，以下图表与明细为空。")
        charts = build_charts(view, display_range=display, show_ma=show_ma, show_ema=show_ema)
        st.caption("图形使用有限 float 近似显示；精确 Decimal 见明细。自然日缺口保留。")
        st.subheader("价格与成交量")
        st.plotly_chart(charts.price, width="stretch", key="price_chart")
        st.subheader("MACD")
        st.plotly_chart(charts.macd, width="stretch", key="macd_chart")
        st.subheader("Wilder RSI")
        st.plotly_chart(charts.rsi, width="stretch", key="rsi_chart")
        _notes(view, display)
        st.session_state["_analysis_view"] = view
    except (QuantPilotError, ValueError, OSError) as exc:
        st.error(f"无法展示当前输入：{exc}")


if __name__ == "__main__":
    main()
