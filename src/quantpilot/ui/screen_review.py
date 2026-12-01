"""Render a reproducible, offline watchlist review and its evidence."""

from datetime import datetime
from decimal import Decimal
from functools import lru_cache

import plotly.graph_objects as go  # type: ignore[import-untyped]
import streamlit as st

from quantpilot.errors import QuantPilotError
from quantpilot.screener.review import (
    DEFAULT_AS_OF,
    HORIZONS,
    SAMPLE_VERSION,
    Coverage,
    OutcomeStatus,
    ReviewReport,
    WindowReview,
    evaluate_review,
    make_review_fixture,
)
from quantpilot.screener.service import RULE_VERSION, ScreenStatus

_STATUS = {
    ScreenStatus.SELECTED: "入选",
    ScreenStatus.NOT_SELECTED: "未入选",
    ScreenStatus.INDETERMINATE: "不可判断",
}
_OUTCOME = {
    OutcomeStatus.OBSERVED: "已取得价格涨跌幅",
    OutcomeStatus.NOT_MATURE: "未成熟",
    OutcomeStatus.MISSING: "缺观测",
}
_ENDPOINT = {"entry": "起点开盘", "exit": "终点收盘"}


def _percent(value: Decimal | None) -> str:
    return "—" if value is None else f"{value:.2%}"


def _points(value: Decimal | None) -> str:
    return "—" if value is None else f"{value:+.2%}"[:-1]


@lru_cache(maxsize=4)
def _report(as_of_text: str) -> ReviewReport:
    # The only input besides the timestamp is the immutable in-process fixture.
    return evaluate_review(make_review_fixture(), datetime.fromisoformat(as_of_text))


def _coverage(group: Coverage) -> str:
    return f"{group.observed}/{group.mature}（{_percent(group.coverage)}）"


def _result_plot(windows: tuple[WindowReview, ...], days: tuple[str, ...]) -> None:
    paired = tuple(
        window.selected.mean_return is not None and window.baseline.mean_return is not None
        for window in windows
    )
    if not any(paired):
        st.info("截至当前时点，没有两组都取得价格涨跌幅的同期场次。")
        return
    fig = go.Figure()
    for label, color, groups in (
        ("入选组", "#007f89", tuple(window.selected for window in windows)),
        ("同期全池", "#677f89", tuple(window.baseline for window in windows)),
    ):
        amounts = tuple(
            group.mean_return if keep else None for group, keep in zip(groups, paired, strict=True)
        )
        fig.add_scatter(
            name=label,
            x=days,
            y=[float(value) if value is not None else None for value in amounts],
            mode="lines+markers",
            line={"width": 2, "color": color},
            hovertemplate="%{x}<br>价格涨跌幅 %{y:.2%}<extra>%{fullData.name}</extra>",
            connectgaps=False,
        )
    fig.update_layout(
        template="plotly_white",
        height=320,
        margin={"l": 65, "r": 25, "t": 20, "b": 40},
        legend={"orientation": "h"},
        hovermode="x unified",
    )
    fig.update_xaxes(title_text="决策日", type="date")
    fig.update_yaxes(title_text="价格涨跌幅", tickformat=".1%")
    st.plotly_chart(fig, width="stretch", key="review_price_changes")


def _drilldown(report: ReviewReport, horizon: int) -> None:
    index = HORIZONS.index(horizon)
    windows = tuple(decision.windows[index] for decision in report.decisions)
    days = tuple(decision.screen.screen_date.isoformat() for decision in report.decisions)
    _result_plot(windows, days)

    def has_pair(window: WindowReview) -> bool:
        return window.selected.mean_return is not None and window.baseline.mean_return is not None

    default = next((i for i in reversed(range(len(windows))) if has_pair(windows[i])), 0)
    with st.expander("逐场覆盖与价格表现"):
        columns: list[dict[str, str | int]] = []
        for day, item in zip(days, windows, strict=True):
            counts = item.baseline.counts
            columns.append(
                {
                    "决策日": day,
                    "计划到期日": item.exit_date.isoformat(),
                    "入选组": item.selected.counts.total,
                    "入选组有效 / 已成熟": _coverage(item.selected.counts),
                    "全池有效 / 已成熟": _coverage(counts),
                    "全池未成熟": counts.not_mature,
                    "全池缺观测": counts.missing,
                    "入选组价格涨跌幅": _percent(item.selected.mean_return),
                    "全池价格涨跌幅": _percent(item.baseline.mean_return),
                }
            )
        st.dataframe(columns, hide_index=True, width="stretch")

    st.subheader("单场与个股")
    day = st.selectbox("决策场次", days, index=default, key="review_session")
    if day is None:
        return
    position = days.index(day)
    decision = report.decisions[position]
    window = windows[position]
    symbols = tuple(str(row.symbol) for row in decision.screen.results)
    statuses = {
        _STATUS[status]: sum(row.status == status for row in decision.screen.results)
        for status in ScreenStatus
    }
    st.caption(" · ".join(f"{name} {count}" for name, count in statuses.items()))
    st.caption(f"观察区间 {window.entry_date} 开盘至 {window.exit_date} 收盘。")
    selected_index = next(
        (i for i, row in enumerate(decision.screen.results) if row.status == ScreenStatus.SELECTED),
        0,
    )
    symbol = st.selectbox("证券", symbols, index=selected_index, key="review_symbol")
    if symbol is None:
        return
    item_index = symbols.index(symbol)
    row = decision.screen.results[item_index]
    outcome = window.outcomes[item_index]
    missing = "、".join(_ENDPOINT[value] for value in outcome.missing_endpoints)
    label = _OUTCOME[outcome.status]
    if missing:
        label += f"（{missing}）"
    st.markdown(f"**{_STATUS[row.status]}** · {label} · {_percent(outcome.outcome_return)}")
    with st.expander("筛选窗口和价格端点快照"):
        decision_payload = row.to_dict()
        st.json({"decision_at": decision.screen.cutoff.isoformat(), "stock": decision_payload})
        payload = window.to_dict()
        payload_rows = payload["outcomes"]
        assert isinstance(payload_rows, list)
        outcome_payload = payload_rows[item_index]
        outcome_payload["price_change"] = outcome_payload.pop("outcome_return")
        st.json(
            {
                "report_as_of": report.as_of.isoformat(),
                "expected_maturity": window.mature_at.isoformat(),
                "outcome": outcome_payload,
            }
        )


def render_review() -> None:
    """Render the workbench review page using the same report as the module CLI."""
    st.header("筛选复盘")
    st.caption(f"合成数据 · {SAMPLE_VERSION} · {RULE_VERSION} · MA20 与 1000 元门槛")
    as_of_text = st.sidebar.text_input(
        "复盘截至时点（含时区）", DEFAULT_AS_OF.isoformat(), key="review_as_of"
    )
    try:
        report = _report(as_of_text.strip())
    except (ValueError, QuantPilotError) as exc:
        st.error(f"无法生成复盘：{exc}")
        return
    st.caption(
        f"{len(report.decisions)} 个决策场次 · {len(report.symbols)} 只固定全池成员。"
        "价格涨跌幅按下一场开盘至计划末场收盘计算。同期全池包含不可判断证券。"
        "每场内按证券等权，两组均有有效价格涨跌幅的场次再等权比较。"
        "实际投资回报还取决于分红、成交和成本。"
    )
    counts = report.screening
    st.markdown(
        f"**筛选统计（证券 × 场次）**  ·  总应评估 {counts.total}  ·  "
        f"实际可判定 {counts.determined}  ·  不可判断 {counts.indeterminate}  ·  "
        f"入选 {counts.selected}"
    )
    st.subheader("同期价格表现")
    st.dataframe(
        [
            {
                "窗口": f"{item.horizon} 场",
                "同期场次": item.paired_sessions,
                "入选组平均涨跌幅": _percent(item.selected_mean_return),
                "同期全池平均涨跌幅": _percent(item.baseline_mean_return),
                "差值（百分点）": _points(item.difference),
            }
            for item in report.summaries
        ],
        hide_index=True,
        width="stretch",
    )
    comparison = "、".join(
        f"{item.horizon} 场窗口无可比场次"
        if item.difference is None
        else f"{item.horizon} 场窗口（{item.paired_sessions} 场可比）入选组与全池差 "
        f"{_points(item.difference)} 个百分点"
        for item in report.summaries
    )
    st.caption(f"{comparison}。")
    st.subheader("观察覆盖（证券 × 场次）")
    st.dataframe(
        [
            {
                "窗口": f"{item.horizon} 场",
                "组别": name,
                "总数": group.total,
                "已成熟": group.mature,
                "未成熟": group.not_mature,
                "有效涨跌幅": group.observed,
                "缺观测": group.missing,
                "已成熟覆盖": _coverage(group),
            }
            for item in report.summaries
            for name, group in (("入选组", item.selected), ("同期全池", item.baseline))
        ],
        hide_index=True,
        width="stretch",
    )
    st.caption("差值为入选组减同期全池。已成熟数包含可计算涨跌幅与端点缺观测两类。")
    if not report.decisions:
        st.info("截至当前时点，尚无完成的筛选决策。")
        return
    horizon = st.selectbox(
        "观察窗口", HORIZONS, format_func=lambda value: f"后续 {value} 场", key="review_horizon"
    )
    if horizon is not None:
        _drilldown(report, horizon)
