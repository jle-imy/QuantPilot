"""Streamlit watchlist and stock detail for the offline, versioned synthetic fixture."""

import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, DecimalException, localcontext

import streamlit as st

from quantpilot.analysis_view import build_view
from quantpilot.data.contracts import DateRange, StockSymbol
from quantpilot.errors import DataValidationError, QuantPilotError
from quantpilot.indicators.contracts import IndicatorName, IndicatorRequest, MAParameters
from quantpilot.indicators.precision import indicator_context
from quantpilot.screener.akshare_fixture import make_akshare_fixture
from quantpilot.screener.inputs import SYNTHETIC_SOURCE_ID, SyntheticPool, exchange_close
from quantpilot.screener.service import (
    RULE_VERSION,
    WINDOW,
    ScreenReport,
    ScreenStatus,
    StockScreen,
)
from quantpilot.screener.synthetic import DEMO_CUTOFF, DEMO_SCREEN_DATE, make_demo_pool
from quantpilot.screener.workspace import detail_source, screen_watchlist
from quantpilot.ui.charts import build_charts, detail_rows
from quantpilot.ui.company import render_company
from quantpilot.ui.comparison import condition_explanation, threshold_panel, time_panel
from quantpilot.ui.presets import preset_picker, preset_save

STATUS_LABELS = {
    ScreenStatus.SELECTED: "入选",
    ScreenStatus.NOT_SELECTED: "未入选",
    ScreenStatus.INDETERMINATE: "不可判断",
}
_REASON = {
    "conditions_met": "收盘高于 MA20，且成交额中位数达到门槛",
    "close_not_above_sma20": "收盘未高于 MA20",
    "median_amount_below_threshold": "成交额中位数低于门槛",
    "no_bar_at_cutoff": "截至此时尚无筛选日的日线",
    "missing_amount": "20 条观测中有成交额缺失",
}


@dataclass(frozen=True)
class _Entries:
    codes: tuple[str, ...]
    symbols: tuple[StockSymbol, ...]
    unloaded: tuple[str, ...]
    invalid: tuple[str, ...]
    duplicates: int


def _symbols(raw: str, pool: SyntheticPool) -> _Entries:
    entries: dict[str, StockSymbol | None] = {}
    invalid: list[str] = []
    duplicates = 0
    for token in re.split(r"[\s,，、;；]+", raw.strip().upper()):
        if not token:
            continue
        symbol: StockSymbol | None
        if re.fullmatch(r"[0-9]{6}", token):
            matches = [s for s in pool.symbols if s.code == token]
            if len(matches) > 1:
                invalid.append(f"{token}（请补全市场后缀）")
                continue
            symbol = matches[0] if matches else None
        else:
            try:
                symbol = StockSymbol.parse(token)
            except DataValidationError:
                invalid.append(token)
                continue
        code = str(symbol) if symbol else token
        if code in entries:
            duplicates += 1
        entries[code] = symbol
    return _Entries(
        tuple(entries),
        tuple(s for s in entries.values() if s),
        tuple(k for k, v in entries.items() if v is None),
        tuple(invalid),
        duplicates,
    )


def _difference(subject: str, value: Decimal, reference: Decimal, unit: str) -> str:
    if value == reference:
        return f"两者相等，差 0 {unit}"
    direction = "高" if value > reference else "低"
    try:
        with localcontext(indicator_context()):
            difference = abs(value - reference)
    except DecimalException:
        return f"{subject}更{direction}（差额超出计算精度）"
    return f"{subject}{direction} {difference} {unit}"


def reason_text(reasons: tuple[str, ...], count: int) -> str:
    """Describe a screening rule decision using the number of observed daily records."""
    return "，".join(
        f"历史不足，仅有 {count}/{WINDOW} 条观测"
        if reason == "insufficient_history"
        else _REASON[reason]
        for reason in reasons
    )


def _assessment(row: StockScreen, threshold: Decimal) -> None:
    reasons = reason_text(row.reasons, row.observation_count)
    st.markdown(f"**{STATUS_LABELS[row.status]}** · {reasons}。")
    close, ma, median = row.close, row.sma20, row.median_amount_cny
    if close is None:
        price = "当日收盘未取得，无法与 MA20 比较"
    elif ma is None:
        price = f"收盘 {close} 元/股，观测不足以计算 MA20"
    else:
        price = f"收盘 {close} 元/股，MA20 {ma} 元/股，" + _difference("收盘", close, ma, "元/股")
        if close == ma:
            price += "，未满足严格大于条件"
    if median is None:
        amount = f"20 期成交额中位数无法计算，门槛 {threshold} 元"
    else:
        amount = f"20 期成交额中位数 {median} 元，门槛 {threshold} 元，"
        amount += _difference("中位数", median, threshold, "元")
        if median == threshold:
            amount += "，恰好达标"
    st.caption(f"{price}。  \n{amount}。")


def _select_detail(symbol: str | None) -> None:
    st.session_state["watch_detail"] = symbol


def _price_history(pool: SyntheticPool, report: ScreenReport, row: StockScreen) -> None:
    source = detail_source(pool, row.symbol, report.screen_date, report.cutoff)
    bars = source.data.bars
    if not bars:
        st.info("最后可见日期：无。截止时点前没有可绘制的日线。")
        return
    latest = row.input_versions[-1].snapshot
    st.caption(
        f"最后可见日期 {bars[-1].trade_date} · 历史 {len(bars)} 条 · "
        f"筛选窗口 {row.observation_count} 条 · 末条版本 {latest.revision} · "
        f"可用时间 {latest.evidence.available_at.isoformat()}"
    )
    view = build_view(source, (IndicatorRequest(IndicatorName.MA, MAParameters(WINDOW)),))
    bounds = (bars[0].trade_date, report.screen_date)
    identity = (pool.source_id, str(row.symbol), bounds)
    if (
        st.session_state.get("_watch_plot_identity") != identity
        or "watch_plot_range" not in st.session_state
    ):
        st.session_state["watch_plot_range"] = bounds
        st.session_state["_watch_plot_identity"] = identity
    selection = st.date_input(
        "图表显示区间",
        min_value=bounds[0],
        max_value=bounds[1],
        key="watch_plot_range",
        help="只裁剪图表。MA20 始终按完整可见历史计算。",
    )
    if isinstance(selection, tuple) and len(selection) == 2:
        display = DateRange(*selection)
        if any(display.start <= bar.trade_date <= display.end for bar in bars):
            chart = build_charts(view, display_range=display).price
            chart.update_layout(title_text=f"{row.symbol} · 日线、MA20 与成交量")
            st.plotly_chart(chart, width="stretch", key="watch_price")
        else:
            st.info("所选显示区间内没有可见日线。")
    else:
        st.info("请选择图表区间的起止日期。")
    with st.expander("完整历史明细与快照依据"):
        st.caption("价格为元/股，成交量为股，成交额为人民币元。空值表示资料缺失或指标尚不可算。")
        st.dataframe(detail_rows(view), hide_index=True, width="stretch")
        st.text(
            f"末条快照 {latest.snapshot_id}\n"
            f"完整历史版本摘要 {source.provenance.source_content_hash}"
        )


def render_watchlist() -> None:
    """Render a list or one stock using only the explicit synthetic pool."""
    fixture = st.sidebar.selectbox(
        "合成日线样本", ("六只边界样本", "AKShare 格式样本"), key="watch_fixture"
    )
    pool = make_demo_pool() if fixture == "六只边界样本" else make_akshare_fixture()
    default_codes = "，".join(map(str, pool.symbols))
    if st.session_state.get("_watch_source") != pool.source_id:
        if st.session_state.get("watch_symbols") == st.session_state.get("_watch_default_codes"):
            st.session_state["watch_symbols"] = default_codes
        st.session_state["_watch_default_codes"] = default_codes
        st.session_state["_watch_source"] = pool.source_id
        _select_detail(None)
    st.session_state.setdefault("watch_symbols", default_codes)
    preset_picker()
    if saved := st.session_state.pop("preset_saved", None):
        st.sidebar.success(f"已保存自选池「{saved}」。")
    raw = st.sidebar.text_area(
        "自选代码",
        key="watch_symbols",
        help="用逗号、空格或换行分隔。只输入一只会直接打开详情。",
    )
    st.session_state.setdefault("watch_date", DEMO_SCREEN_DATE)
    st.session_state.setdefault("watch_cutoff", DEMO_CUTOFF.isoformat())
    st.session_state.setdefault("watch_threshold", "1000")
    day = st.sidebar.date_input("筛选日期", value=None, key="watch_date")
    cutoff_text = st.sidebar.text_input("截止时点（含时区）", value=None, key="watch_cutoff") or ""
    threshold_text = (
        st.sidebar.text_input(
            "20 期成交额中位数门槛（人民币元）", value=None, key="watch_threshold"
        )
        or ""
    )
    st.header("自选股筛选")
    st.caption(f"合成数据 · {pool.source_id} · 不复权日线")
    if fixture == "AKShare 格式样本":
        st.caption(
            "人工构造的接口响应。成交量由手换算为股，成交额为元；版本按接收、可用及封存时间回放。"
        )
    try:
        entries = _symbols(raw, pool)
        symbols = entries.symbols
        try:
            cutoff = datetime.fromisoformat(cutoff_text.strip())
        except ValueError as exc:
            raise DataValidationError("截止时点格式无效，例如 2026-04-30T16:00:00+08:00。") from exc
        if cutoff.utcoffset() is None:
            raise DataValidationError("截止时点必须带时区，例如 +08:00。")
        if type(day) is not date or cutoff < exchange_close(day):
            raise DataValidationError("截止时点须在筛选日北京时间 15:00 收盘时或之后。")
        try:
            threshold = Decimal(threshold_text.strip())
        except DecimalException as exc:
            raise DataValidationError("成交额门槛须为有限非负数，单位为人民币元。") from exc
        if not threshold.is_finite() or threshold < 0:
            raise DataValidationError("成交额门槛须为有限非负数，单位为人民币元。")
        report, unknown = screen_watchlist(pool, symbols, day, cutoff, threshold)
    except (ValueError, QuantPilotError) as exc:
        st.error(str(exc))
        return
    unloaded = (*map(str, unknown), *entries.unloaded)
    if entries.invalid:
        st.warning(
            f"非法代码 {len(entries.invalid)} 项：{'、'.join(entries.invalid)}。请修正后保存。"
        )
    elif entries.codes:
        preset_save(entries.codes, day, cutoff, threshold)
    if entries.duplicates:
        st.caption(f"已合并 {entries.duplicates} 个重复代码。")
    st.caption(f"筛选日 {day} · 截止 {cutoff.isoformat()} · 规则 {RULE_VERSION}")
    if not entries.codes:
        st.info("请输入至少一个自选代码。")
        return
    st.write(
        f"有效代码 {len(entries.codes)} 只 · 实际评估 {len(report.results)} 只　·　"
        + "　·　".join(
            f"{label} {sum(row.status == status for row in report.results)}"
            for status, label in STATUS_LABELS.items()
        )
        + f"　·　未加载 {len(unloaded)}"
    )
    if st.session_state.get("_watch_members") != (symbols, unloaded):
        _select_detail(None)
        st.session_state["watch_filter"] = "全部"
        st.session_state["_watch_members"] = (symbols, unloaded)
    selected_filter = st.radio(
        "查看状态",
        ("全部", *STATUS_LABELS.values(), "未加载"),
        horizontal=True,
        key="watch_filter",
        on_change=_select_detail,
        args=(None,),
    )
    if unloaded and selected_filter in ("全部", "未加载"):
        st.info(f"未加载：{'、'.join(unloaded)}。当前合成样本中没有这些证券。")
    single = len(report.results) == 1 and not unloaded
    selected = str(report.results[0].symbol) if single else st.session_state.get("watch_detail")
    detail = next((row for row in report.results if str(row.symbol) == selected), None)
    if (
        detail is not None
        and selected_filter not in ("全部", STATUS_LABELS[detail.status])
        and single
    ):
        detail = None
    if detail is None:
        visible_rows = [
            r for r in report.results if selected_filter in ("全部", STATUS_LABELS[r.status])
        ]
        if not visible_rows and not (unloaded and selected_filter in ("全部", "未加载")):
            st.info("当前名单没有此状态的证券。")
        for row in visible_rows:
            code, assessment = st.columns([1, 4])
            code.button(
                str(row.symbol),
                key=f"watch_open_{row.symbol}",
                on_click=_select_detail,
                args=(str(row.symbol),),
                help="查看同一时点的价格与成交量",
            )
            with assessment:
                _assessment(row, threshold)
        threshold_panel(pool, report)
    else:
        if not single:
            st.button("返回名单", key="watch_back", on_click=_select_detail, args=(None,))
        st.subheader(str(detail.symbol))
        _assessment(detail, threshold)
        prices, changes, company = st.tabs(
            ["行情与依据", "变动比较", "公司研究"], key="watch_detail_tab", on_change="rerun"
        )
        with prices:
            condition_explanation(detail, threshold)
            _price_history(pool, report, detail)
        with changes:
            time_panel(pool, report, detail)
            threshold_panel(pool, report)
        with company:
            if pool.source_id == SYNTHETIC_SOURCE_ID:
                render_company(detail, report)
            else:
                st.info("此格式样本只包含合成日线，未加载同源公司资料。")
    st.caption("筛选仅评估价格和成交额。公司资料可在个股详情中单独查看，未来表现见筛选复盘。")
