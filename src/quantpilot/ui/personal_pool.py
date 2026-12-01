"""Inspect a synthetic universe or explicitly manage the user's local SQLite data."""

import streamlit as st

from quantpilot.errors import QuantPilotError
from quantpilot.screener.personal_store import PersonalPoolStore, PoolSummary
from quantpilot.screener.personal_sync import MAX_SYNC_SYMBOLS, synchronize_pool
from quantpilot.screener.synthetic_universe import synthetic_universe
from quantpilot.ui.mode import is_public_demo
from quantpilot.ui.personal_save import personal_store
from quantpilot.ui.terminal_csv import show_daily_result


def render_universe() -> None:
    universe = synthetic_universe()
    st.header("20 股多风格合成样本池")
    st.caption("200 个合成工作日，停牌证券保留日期缺口。宽基以 1000 点起步。")
    members = {m.history.code: m for m in universe.members}
    code = st.selectbox(
        "选择合成股票",
        tuple(members),
        key="universe_code",
        format_func=lambda c: f"{c} · {members[c].style}",
    )
    with st.expander("合成宽基基准"):
        benchmark_table = st.empty()
    member = members[code]
    show_daily_result(
        member.history,
        "20 股合成样本池",
        "universe",
        synthetic=True,
        corporate_actions=member.corporate_actions,
    )
    cutoff = st.session_state.get("universe_cutoff") or universe.benchmark.points[-1].day
    benchmark_table.dataframe(
        [
            {"日期": p.day.isoformat(), "收盘点位": str(p.close)}
            for p in universe.benchmark.points
            if p.day <= cutoff
        ],
        hide_index=True,
    )


def _sync(store: PersonalPoolStore, codes: tuple[str, ...]) -> None:
    with st.expander("手动增量同步 Tushare 日线"):
        enabled = st.checkbox(
            "启用 Tushare 请求并将增量保存至本机，仅供本人非商业研究", key="pool_sync_consent"
        )
        selection = st.multiselect(
            "本轮同步股票（最多 30 只）",
            codes,
            default=codes[:MAX_SYNC_SYMBOLS],
            max_selections=MAX_SYNC_SYMBOLS,
            key="pool_sync_selection",
        )
        if st.button("同步所选股票", disabled=not (enabled and selection)) and enabled:
            with st.spinner("按各股末日增量查询…"):
                st.session_state["_pool_sync_results"] = synchronize_pool(
                    store, tuple(selection), enabled=enabled
                )
            st.rerun()
        if results := st.session_state.get("_pool_sync_results"):
            st.caption("最近一轮同步")
            st.dataframe(
                [
                    {"代码": r.symbol, "状态": r.status, "新增": r.added, "说明": r.detail}
                    for r in results
                ],
                hide_index=True,
            )


def _manage(store: PersonalPoolStore, summaries: tuple[PoolSummary, ...]) -> None:
    if not summaries:
        st.info("本机股票池为空。可在单股 CSV 或 Tushare 页面确认用途后保存完整日线。")
        return
    st.dataframe(
        [
            {
                "代码": s.symbol,
                "观测数": s.count,
                "首日": s.first_date.isoformat(),
                "末日": s.last_date.isoformat(),
                "含复权因子": s.has_adj_factor,
                "最近接收时间（UTC）": s.received_at.isoformat(),
            }
            for s in summaries
        ],
        hide_index=True,
    )
    codes = tuple(s.symbol for s in summaries)
    code = st.selectbox("查看本机股票", codes, key="pool_symbol")
    _sync(store, codes)
    with st.expander("移除单股或清空本机股票池"):
        st.caption("删除后须重新导入才能恢复行情。")
        left, right = st.columns(2)
        if left.button(f"移除单股 {code}", key="pool_remove"):
            store.remove(code)
            st.session_state.pop("_pool_sync_results", None)
            st.rerun()
        if right.button("清空本机股票池", key="pool_clear", type="primary"):
            store.clear()
            st.session_state.pop("_pool_sync_results", None)
            st.rerun()
    history = store.read(code)
    if history.rows:
        show_daily_result(history, "本机私有 SQLite · 按已导入版本回看", "personal")


def render_personal_pool() -> None:
    st.header("本机私有股票池")
    if is_public_demo():
        st.info("公开只读演示模式不开放服务端私有 SQLite 股票池。")
        return
    try:
        store = personal_store()
        _manage(store, store.summaries())
    except QuantPilotError as exc:
        st.error(str(exc))
