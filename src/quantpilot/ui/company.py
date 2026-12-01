"""Synthetic filings, valuation and announcements in the stock details."""

from datetime import datetime
from decimal import Decimal

import streamlit as st

from quantpilot.governance.temporal import PointInTimeSnapshot
from quantpilot.screener.company import (
    Announcement,
    CompanyMetric,
    CompanyVersion,
    FinancialStatement,
    company_research,
    make_company_book,
)
from quantpilot.screener.service import ScreenReport, StockScreen

_REASONS = {
    "missing_current_report": "尚无可见的本期财报",
    "missing_current_profit": "本期归母净利润缺失",
    "missing_comparable_report": "缺少上年同期财报",
    "missing_comparable_profit": "上年同期归母净利润缺失",
    "zero_comparable_profit": "上年同期归母净利润为零",
    "negative_comparable_profit": "上年同期亏损，比例无法比较",
    "prior_loss_to_profit": "由亏转盈，比例无法比较",
    "missing_screen_close": "筛选日收盘尚不可见",
    "missing_annual_report": "尚无可见的年度财报",
    "missing_annual_eps": "最新年度基本每股收益缺失",
    "zero_annual_eps": "最新年度基本每股收益为零",
    "negative_annual_eps": "最新年度基本每股收益为负",
    "numeric_range": "结果超出固定计算精度",
}


def _text(value: Decimal | None) -> str:
    return "缺失" if value is None else str(value).upper()


def _time(value: datetime | None) -> str:
    return "未记录" if value is None else value.isoformat(sep=" ")


def _metric(name: str, metric: CompanyMetric, unit: str) -> None:
    if metric.value is not None:
        st.markdown(f"**{name}**　{_text(metric.value)}{unit}")
    else:
        reasons = "；".join(_REASONS[reason] for reason in metric.reasons)
        st.markdown(f"**{name}**　不可计算 · {reasons}")


def _metadata(snapshot: PointInTimeSnapshot) -> None:
    evidence = snapshot.evidence
    st.caption(
        f"来源 {snapshot.source_id} · 版本 {snapshot.revision} · "
        f"经济日期 {evidence.economic_date}  \n"
        f"披露 {_time(evidence.published_at)} · 接收 {_time(evidence.received_at)}  \n"
        f"可用 {_time(evidence.available_at)} · 封存 {_time(snapshot.sealed_at)}"
    )
    if evidence.revision_at is not None:
        st.caption(
            f"更正披露 {_time(evidence.revision_at)} · 获知 {_time(evidence.revision_known_at)}"
        )
    st.text(f"快照 {snapshot.snapshot_id}")


def _filing(label: str, version: CompanyVersion | None) -> None:
    if version is None:
        return
    record = version.record
    assert isinstance(record, FinancialStatement)
    st.text(f"{label} {record.period_end} · 累计归母净利润 {_text(record.net_profit_cny)} 元")
    if record.period_end.month == 12:
        st.text(f"年度基本每股收益 {_text(record.annual_basic_eps_cny)} 元/股")
    _metadata(version.snapshot)


def render_company(row: StockScreen, report: ScreenReport) -> None:
    """Render independent company context for the current synthetic screen row."""
    price = row.input_versions[-1] if row.close is not None else None
    company = company_research(
        make_company_book(), row.symbol, report.screen_date, report.cutoff, price
    )
    st.markdown("### 公司研究")
    st.caption(
        "内置合成财报、估值与公告 · 与筛选采用相同截止时点。"
        "静态 PE 使用当天不复权收盘与最新年度基本 EPS。"
    )
    _metric("归母净利润同比", company.profit_yoy_pct, "%")
    _metric("静态 PE", company.static_pe, " 倍")
    if any((company.current, company.comparable, company.annual, company.price)):
        with st.expander("财务及估值依据"):
            _filing("本期", company.current)
            _filing("上年同期", company.comparable)
            _filing("最新年度", company.annual)
            if company.price is not None:
                st.text(f"筛选日不复权收盘 {_text(company.price.bar.close)} 元/股")
                _metadata(company.price.snapshot)
    st.markdown("#### 合成公告")
    if not company.announcements:
        st.caption("截止时点前无可见的合成公告。")
    for version in company.announcements:
        notice = version.record
        assert isinstance(notice, Announcement)
        st.text(notice.title)
        st.text(notice.summary)
        with st.expander(f"公告依据 · {notice.record_id}"):
            _metadata(version.snapshot)
