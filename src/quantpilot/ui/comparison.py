"""Show the specific observations and conditions behind a change of screening result."""

from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

import streamlit as st

from quantpilot.errors import QuantPilotError
from quantpilot.screener.comparison import compare_thresholds, compare_times
from quantpilot.screener.inputs import SyntheticBarVersion, SyntheticPool, exchange_close
from quantpilot.screener.service import ScreenReport, ScreenStatus, StockScreen


def condition_explanation(row: StockScreen, threshold: Decimal) -> None:
    supported, failed, gaps = [], [], []
    if row.close is None or row.sma20 is None:
        gaps.append("缺筛选日收盘" if row.close is None else "观测不足 20 条，缺 MA20")
    elif row.close > row.sma20:
        supported.append("收盘严格高于 MA20")
    else:
        failed.append("收盘须严格高于 MA20")
    if row.median_amount_cny is None:
        gaps.append("成交额中位数不可算")
    elif row.median_amount_cny >= threshold:
        supported.append("成交额达到门槛")
    else:
        failed.append("成交额未达门槛")
    for title, items in (("支持条件", supported), ("未满足条件", failed), ("数据缺口", gaps)):
        if items:
            st.write(f"{title}　{'、'.join(items)}")
    if len(failed) > 1:
        st.caption("两项均未满足，单独放宽任一项仍无法入选。")
    elif gaps:
        st.caption("现有资料不足以给出完整筛选判定。")


def _snapshot(version: SyntheticBarVersion) -> str:
    s = version.snapshot
    return (
        f"{version.bar.trade_date} · v{s.revision} · 收盘 {version.bar.close} 元/股 · "
        f"成交额 {version.bar.amount if version.bar.amount is not None else '缺失'} 元 · "
        f"可用 {s.evidence.available_at.isoformat()} · 封存 {s.sealed_at.isoformat()} · "
        f"{s.snapshot_id}"
    )


def time_panel(pool: SyntheticPool, report: ScreenReport, row: StockScreen) -> None:
    if not st.checkbox("比较两个截止时点", key="compare_time"):
        return
    day = st.date_input("对照筛选日", report.screen_date, key="compare_day")
    if not isinstance(day, date):
        return
    default = min(report.cutoff, exchange_close(day) + timedelta(hours=1))
    raw = st.text_input("对照截止时点（含时区）", default.isoformat(), key="compare_cutoff")
    try:
        before = datetime.fromisoformat(raw)
        diff = compare_times(
            pool,
            row.symbol,
            day,
            before,
            report.screen_date,
            report.cutoff,
            report.min_median_amount_cny,
        )
    except (ValueError, QuantPilotError) as exc:
        st.warning(f"无法比较时点。{exc}")
        return
    st.caption(
        f"对照 {before.isoformat()} → 当前 {report.cutoff.isoformat()} · "
        f"两次门槛均为 {report.min_median_amount_cny} 元。"
    )

    def metrics(r: StockScreen) -> str:
        labels = {
            ScreenStatus.SELECTED: "入选",
            ScreenStatus.NOT_SELECTED: "未入选",
            ScreenStatus.INDETERMINATE: "不可判断",
        }
        return (
            f"{labels[r.status]} · 收盘 {r.close if r.close is not None else '未知'} 元/股 · "
            f"MA20 {r.sma20 if r.sma20 is not None else '未知'} 元/股 · "
            f"成交额中位数 {r.median_amount_cny if r.median_amount_cny is not None else '未知'} 元"
        )

    st.write("对照　" + metrics(diff.earlier))
    st.write("当前　" + metrics(diff.later))

    def verdicts(r: StockScreen) -> tuple[str, str]:
        price = (
            "资料不足"
            if r.close is None or r.sma20 is None
            else ("满足" if r.close > r.sma20 else "未满足")
        )
        amount = (
            "资料不足"
            if r.median_amount_cny is None
            else ("满足" if r.median_amount_cny >= report.min_median_amount_cny else "未满足")
        )
        return price, amount

    old_price, old_amount = verdicts(diff.earlier)
    new_price, new_amount = verdicts(diff.later)
    st.write(f"价格条件　{old_price} → {new_price}　·　成交额条件　{old_amount} → {new_amount}")
    if old_price != new_price and old_amount != new_amount:
        st.caption("两项条件的判定均变化，无法归为单一条件。")
    st.write(f"新到日线 {len(diff.arrivals)} 条 · 已有日线修订 {len(diff.revisions)} 条")
    days_in = "、".join(map(str, diff.entered)) or "无"
    days_out = "、".join(map(str, diff.dropped)) or "无"
    st.caption(f"筛选窗口新增日期 {days_in}。移出日期 {days_out}。")
    if not diff.arrivals and not diff.revisions and not diff.entered and not diff.dropped:
        st.caption("两个时点的输入版本和观察窗口一致。")
    if row.status is ScreenStatus.INDETERMINATE:
        st.caption("当前时点仍缺资料，详见上方数据缺口。")
    if len(diff.arrivals) + len(diff.revisions) > 1:
        st.caption("多条输入同时变化，无法把总差异唯一归因到其中一条。")
    if diff.arrivals or diff.revisions:
        with st.expander("核对变化的输入版本"):
            for v in diff.arrivals:
                st.text("新到　" + _snapshot(v))
            for old, new in diff.revisions:
                st.text("修订前　" + _snapshot(old) + "\n修订后　" + _snapshot(new))


def threshold_panel(pool: SyntheticPool, report: ScreenReport) -> None:
    if not st.checkbox("比较两个成交额门槛", key="compare_threshold"):
        return
    value = st.text_input("试算门槛（人民币元）", "1001", key="proposed_threshold")
    try:
        proposed = Decimal(value)
        diff = compare_thresholds(pool, report, proposed)
    except (InvalidOperation, QuantPilotError) as exc:
        st.warning(f"请输入有限非负的试算门槛。{exc}")
        return
    st.caption(
        f"固定 {report.cutoff.isoformat()} 的输入版本。原门槛 {report.min_median_amount_cny} 元"
        f" → 试算 {proposed} 元，仅成交额条件变化。"
    )
    for label, symbols in (
        ("新增入选", diff.entered),
        ("退出入选", diff.exited),
        ("入选状态不变", diff.unchanged),
    ):
        st.write(f"{label} {len(symbols)} 只　" + ("、".join(map(str, symbols)) or "无"))
    for row in report.results:
        if row.symbol in (*diff.entered, *diff.exited):
            st.caption(f"{row.symbol} · 成交额中位数 {row.median_amount_cny} 元。")
