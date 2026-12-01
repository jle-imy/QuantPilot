"""Read-only cross sections and portfolio rotation in the local workbench."""

from decimal import Decimal, DecimalException, localcontext

import streamlit as st

from quantpilot.backtest.ashare import CostMode, SignalMode
from quantpilot.backtest.contracts import Side
from quantpilot.backtest.rotation import RotationResult, run_rotation
from quantpilot.backtest.single_stock import OrderStatus, SingleStockConfig
from quantpilot.errors import DataValidationError, QuantPilotError
from quantpilot.indicators.precision import indicator_context
from quantpilot.screener.multi_factor import (
    Channel,
    CrossSection,
    MultiFactorRule,
    Ranking,
    select_cross_section,
)
from quantpilot.screener.personal_store import PoolSummary
from quantpilot.screener.service import DailyHistory
from quantpilot.screener.synthetic_universe import SyntheticUniverse, synthetic_universe
from quantpilot.ui.charts import build_monthly_heatmap, build_rotation_charts
from quantpilot.ui.mode import is_public_demo
from quantpilot.ui.personal_save import personal_store

_SYNTHETIC = "内置 20 股多风格样本池（免 Token）"
_PERSONAL = "本机私有股票池 SQLite"
_EQUAL_WEIGHT = "池内等权买入持有"
_SIGNAL_MODES = {SignalMode.RAW: "不复权", SignalMode.DYNAMIC_QFQ: "时点动态前复权"}
_ORDER_LABELS = {
    OrderStatus.FILLED: "已成交",
    OrderStatus.INSUFFICIENT_AT_SIGNAL: "信号时资金不足",
    OrderStatus.INSUFFICIENT_AT_OPEN: "开盘资金不足一手",
    OrderStatus.PENDING: "待成交（区间末日）",
    OrderStatus.LIMIT_UP_BLOCKED: "开盘涨停拦截买入",
    OrderStatus.LIMIT_DOWN_BLOCKED: "开盘跌停拦截卖出",
    OrderStatus.SUSPENDED_AT_OPEN: "开盘停牌或缺行情",
}
_RESULT_KEY = "_rotation_result"


def _text(value: Decimal | None) -> str | None:
    return None if value is None else str(value)


def _percent(value: Decimal | None) -> str:
    return "—" if value is None else format(value, "%")


def _optional_decimal(text: str) -> Decimal | None:
    return Decimal(text) if text.strip() else None


def _rule(synthetic: bool) -> MultiFactorRule:
    with st.expander("横截面规则（快照与回测共用）", expanded=True):
        a, b, c = st.columns(3)
        top_k = a.number_input("Top-K 入选数", min_value=1, value=3, key="rot_top_k")
        ranking = b.selectbox("排序规则", list(Ranking), format_func=str, key="rot_rank")
        signal = c.selectbox(
            "信号价格",
            list(SignalMode),
            index=int(synthetic),
            format_func=_SIGNAL_MODES.__getitem__,
            key="rot_synthetic_signal" if synthetic else "rot_personal_signal",
        )
        trend = a.checkbox("要求收盘站上 MA", value=True, key="rot_trend")
        ma = b.number_input("MA 窗口", min_value=1, value=20, key="rot_ma")
        roc = c.number_input("ROC 窗口", min_value=1, value=20, key="rot_roc")
        channel = a.selectbox("通道条件", list(Channel), format_func=str, key="rot_channel")
        donchian = b.number_input("唐奇安窗口", min_value=1, value=20, key="rot_donchian")
        bollinger = c.number_input("布林窗口", min_value=1, value=20, key="rot_bollinger")
        amount = a.number_input("成交额窗口", min_value=1, value=20, key="rot_amount_window")
        rsi = b.number_input("RSI 周期", min_value=1, value=14, key="rot_rsi")
        atr = c.number_input("ATR 周期", min_value=1, value=14, key="rot_atr")
        min_amount = a.text_input("成交额中位数下限（元）", key="rot_min_amount")
        max_rsi = b.text_input("RSI 上限（0–100）", key="rot_max_rsi")
        max_atr = c.text_input("ATR 占比上限（小数）", key="rot_max_atr")
        st.caption("数值门槛留空即关闭。ATR 占比的 0.05 表示 5%。窗口按各股实际观测计数。")
    return MultiFactorRule(
        top_k=top_k,
        ranking=ranking,
        signal_mode=signal,
        require_trend=trend,
        ma_window=ma,
        amount_window=amount,
        min_median_amount_cny=_optional_decimal(min_amount),
        channel=channel,
        donchian_window=donchian,
        bollinger_window=bollinger,
        rsi_period=rsi,
        max_rsi=_optional_decimal(max_rsi),
        atr_period=atr,
        max_atr_pct=_optional_decimal(max_atr),
        roc_period=roc,
    )


def _personal_histories() -> tuple[tuple[DailyHistory, ...], tuple[PoolSummary, ...]]:
    store = personal_store()
    summaries = store.summaries()
    if len(summaries) < 2:
        return (), summaries
    histories = tuple(store.read(s.symbol) for s in summaries)
    if store.summaries() != summaries or any(
        len(h.rows) != s.count
        or h.rows[0].trade_date != s.first_date
        or h.rows[-1].trade_date != s.last_date
        for h, s in zip(histories, summaries, strict=True)
    ):
        raise DataValidationError("读取时本机股票池发生变更，请重试。")
    return histories, summaries


def _delta(value: Decimal | None, threshold: Decimal | None) -> str | None:
    return None if value is None or threshold is None else str(value - threshold)


def _section_table(section: CrossSection, rule: MultiFactorRule) -> None:
    rows = []
    candidates = sorted(section.candidates, key=lambda item: (item.rank is None, item.rank or 0))
    with localcontext(indicator_context()):
        for item in candidates:
            row = {
                "代码": item.symbol,
                "名次": str(item.rank) if item.rank is not None else None,
                "状态": item.status.value,
                "说明": "；".join(item.reasons),
                "排序分数": _text(item.score),
            }
            if data := item.readings:
                band = {
                    Channel.NONE: None,
                    Channel.DONCHIAN: data.donchian_upper,
                    Channel.BOLLINGER_MIDDLE: data.bollinger_middle,
                    Channel.BOLLINGER_UPPER: data.bollinger_upper,
                }[rule.channel]
                row.update(
                    {
                        "收盘": _text(data.close),
                        "MA": _text(data.average),
                        "收盘减 MA": _delta(data.close, data.average),
                        "成交额中位数（元）": _text(data.median_amount),
                        "成交额减下限": _delta(data.median_amount, rule.min_median_amount_cny),
                        "前期唐奇安上轨": _text(data.donchian_upper),
                        "布林中轨": _text(data.bollinger_middle),
                        "布林上轨": _text(data.bollinger_upper),
                        "收盘减所选通道线": _delta(data.close, band),
                        "RSI": _text(data.rsi),
                        "RSI 上限减实际": _delta(rule.max_rsi, data.rsi),
                        "ATR": _text(data.atr),
                        "ATR/收盘": _text(data.atr_pct),
                        "ATR 占比上限减实际": _delta(rule.max_atr_pct, data.atr_pct),
                        "ROC": _text(data.roc),
                    }
                )
            rows.append(row)
    st.dataframe(rows, hide_index=True, width="stretch")


def _snapshot(histories: tuple[DailyHistory, ...], rule: MultiFactorRule, synthetic: bool) -> None:
    first = min(history.rows[0].trade_date for history in histories)
    last = max(history.rows[-1].trade_date for history in histories)
    cutoff = st.date_input(
        "收盘快照日期",
        value=last,
        min_value=first,
        max_value=last,
        key="rot_synthetic_date" if synthetic else "rot_personal_date",
    )
    section = select_cross_section(histories, cutoff, rule)
    st.caption(
        "按名次显示 Top-K 及其余合格证券。缺失输入、预热不足或未达标的证券保留原状态。"
        "表中指标及门槛差额保留 Decimal 原文。"
    )
    if section.targets:
        st.write(f"入选顺序 · {', '.join(section.targets)}")
    else:
        st.info("该日无入选证券。")
    _section_table(section, rule)


def _execution(rule: MultiFactorRule) -> tuple[int, SingleStockConfig]:
    with st.expander("调仓、资金与成本", expanded=True):
        a, b, c = st.columns(3)
        interval = a.number_input("调仓间隔（组合观察日）", min_value=1, value=10, key="rot_every")
        cash = b.text_input("初始资金（元）", "100000.00", key="rot_cash")
        slip = c.text_input("单边滑点（bps）", "10", key="rot_slip")
        mode = st.radio("成本模式", ("A 股标准", "统一双向费率"), horizontal=True, key="rot_cost")
        commission, minimum, stamp, transfer, fee = "1.5", "5.00", "5", "", "10"
        if mode == "A 股标准":
            a, b, c, d = st.columns(4)
            commission = a.text_input("双向佣金（bps）", commission, key="rot_commission")
            minimum = b.text_input("单笔最低佣金（元）", minimum, key="rot_minimum")
            stamp = c.text_input("卖出印花税（bps）", stamp, key="rot_stamp")
            transfer = d.text_input(
                "双向过户费（bps）", placeholder="留空按市场", key="rot_transfer"
            )
        else:
            fee = st.text_input("双向手续费率（bps）", fee, key="rot_fee")
        limits = st.checkbox("启用开盘涨跌停拦截", value=True, key="rot_limits")
        st.caption("收盘选股，下一组合日开盘先卖后买，按整手和可用现金买入。")
    return interval, SingleStockConfig(
        initial_cash=Decimal(cash),
        fee_bps=Decimal(fee),
        slippage_bps=Decimal(slip),
        cost_mode=CostMode.A_SHARE_STANDARD if mode == "A 股标准" else CostMode.SYMMETRIC_BPS,
        commission_bps=Decimal(commission),
        minimum_commission=Decimal(minimum),
        stamp_duty_bps=Decimal(stamp),
        transfer_fee_bps=_optional_decimal(transfer),
        enforce_price_limits=limits,
        signal_mode=rule.signal_mode,
    )


def _benchmark(histories: tuple[DailyHistory, ...], synthetic: bool) -> tuple[str, str | None]:
    if synthetic:
        st.caption("基准 · 同源合成宽基（买入持有，起始资金与组合相同）")
        return "同源合成宽基", None
    first = min(h.rows[0].trade_date for h in histories)
    codes = [h.code for h in histories if h.rows[0].trade_date == first]
    name = st.selectbox("私有池基准", [_EQUAL_WEIGHT, *codes], key="rot_benchmark")
    st.caption("候选基准仅含本机池首日有报价的证券，按无交易成本的买入持有口径计算。")
    return name, None if name == _EQUAL_WEIGHT else name


def _comparison(result: RotationResult, benchmark: str) -> None:
    perf = result.performance
    bp = result.benchmark_performance
    relative = result.relative
    for column, (name, value, spec) in zip(
        st.columns(4),
        (
            ("累计超额", relative.cumulative_excess[-1], ".2%"),
            ("年化超额", relative.annualized_excess, ".2%"),
            ("信息比率 IR", relative.information_ratio, ".3f"),
            ("累计双边换手率", relative.two_sided_turnover, ".2%"),
        ),
        strict=True,
    ):
        column.metric(
            name,
            "—" if value is None else format(value, spec),
            help="该统计量未定义。" if value is None else f"原始 Decimal · {value}",
        )
    with localcontext(indicator_context()):
        start, end = result.daily[0], result.daily[-1]
        compare = (
            ("期末净资产（元）", str(end.equity), str(end.benchmark_equity)),
            (
                "累计收益率",
                _percent(end.equity / start.equity - 1),
                _percent(end.benchmark_equity / start.benchmark_equity - 1),
            ),
            ("年化收益率", _percent(perf.annualized_return), _percent(bp.annualized_return)),
            (
                "年化波动率",
                _percent(perf.annualized_volatility),
                _percent(bp.annualized_volatility),
            ),
            ("最大回撤", _percent(result.max_drawdown), _percent(result.benchmark_max_drawdown)),
            ("Sharpe", _text(perf.sharpe_ratio), _text(bp.sharpe_ratio)),
            ("Calmar", _text(perf.calmar_ratio), _text(bp.calmar_ratio)),
            ("已实现卖出胜率", _percent(perf.win_rate), _percent(bp.win_rate)),
            ("已实现盈亏比", _text(perf.profit_loss_ratio), _text(bp.profit_loss_ratio)),
        )
    st.dataframe(
        [{"绩效指标": name, "轮动策略": value, benchmark: base} for name, value, base in compare],
        hide_index=True,
        width="stretch",
    )


def _orders(result: RotationResult) -> None:
    st.subheader("实际成交与未成交委托")
    if not result.orders:
        st.info("该回测区间没有生成委托。")
        return
    st.caption(
        " · ".join(
            f"{_ORDER_LABELS[status]} {count} 笔" for status, count in result.order_counts.items()
        )
    )
    trades, blocked = [], []
    for order in result.orders:
        common = {
            "代码": order.symbol,
            "信号日（收盘）": order.signal_day.isoformat(),
            "尝试日（开盘）": order.attempt_day.isoformat() if order.attempt_day else None,
            "方向": "买入" if order.side is Side.BUY else "卖出",
            "信号日参考收盘价": str(order.reference_close),
            "买入预算（元）": _text(order.budget),
        }
        if (trade := order.trade) is None:
            blocked.append({**common, "未成交原因": _ORDER_LABELS[order.status]})
        else:
            trades.append(
                {
                    **common,
                    "成交股数": trade.shares,
                    "原始开盘价": str(trade.open_price),
                    "成交价": str(trade.fill_price),
                    "佣金（元）": str(trade.commission),
                    "印花税（元）": str(trade.stamp_duty),
                    "过户费（元）": str(trade.transfer_fee),
                    "总税费（元）": str(trade.fees),
                    "滑点（元）": str(trade.slippage),
                    "成交后现金（元）": str(trade.cash_after),
                    "成交后股数": trade.shares_after,
                }
            )
    with st.expander("实际成交", expanded=bool(trades)):
        if trades:
            st.dataframe(trades, hide_index=True, width="stretch")
        else:
            st.caption("无实际成交。")
    with st.expander("未成交委托（含末日待成交）"):
        if blocked:
            st.dataframe(blocked, hide_index=True, width="stretch")
        else:
            st.caption("无未成交委托。")


def _ledger(result: RotationResult) -> None:
    with st.expander("每日估值与持仓账本"):
        marks = {row.day: row for row in result.daily}
        day = st.selectbox("持仓估值日", list(reversed(marks)), key="rot_mark_day")
        positions = marks[day].positions
        if positions:
            st.dataframe(
                [
                    {"代码": p.symbol, "股数": p.shares, "估值价": str(p.mark), "停牌": p.suspended}
                    for p in positions
                ],
                hide_index=True,
                width="stretch",
            )
        else:
            st.caption("该日收盘为空仓。")
        st.dataframe(
            [
                {
                    "估值日期": row.day.isoformat(),
                    "现金（元）": str(row.cash),
                    "策略净资产（元）": str(row.equity),
                    "基准净资产（元）": str(row.benchmark_equity),
                    "成交名义额（元）": str(row.traded_notional),
                    "持股数目": len(row.positions),
                }
                for row in result.daily
            ],
            hide_index=True,
            width="stretch",
        )
    with st.expander("送转与红利入账"):
        if result.postings:
            st.dataframe(
                [
                    {
                        "代码": symbol,
                        "除权日": posting.action.ex_date.isoformat(),
                        "送转前股数": posting.shares_before,
                        "送转后股数": posting.shares_after,
                        "到账现金红利（元）": str(posting.cash_dividend),
                    }
                    for symbol, posting in result.postings
                ],
                hide_index=True,
                width="stretch",
            )
        else:
            st.caption("无隔夜持仓权益入账。")


def _signals(result: RotationResult, rule: MultiFactorRule) -> None:
    with st.expander("调仓信号与收盘排名"):
        if not result.decisions:
            st.caption("区间内没有达到调仓预热条件。")
            return
        st.dataframe(
            [
                {"决策日": decision.as_of.isoformat(), "目标持股": ", ".join(decision.targets)}
                for decision in result.decisions
            ],
            hide_index=True,
            width="stretch",
        )
        sections = {decision.as_of: decision for decision in result.decisions}
        day = st.selectbox("查看该日横截面", list(reversed(sections)), key="rot_decision_day")
        _section_table(sections[day], rule)


def _backtest(
    universe: SyntheticUniverse | None,
    histories: tuple[DailyHistory, ...],
    rule: MultiFactorRule,
    revision: tuple[PoolSummary, ...],
) -> None:
    benchmark_name, benchmark_code = _benchmark(histories, universe is not None)
    interval, config = _execution(rule)
    source = universe if universe is not None else histories
    inputs = (source, rule, interval, config, benchmark_code, revision)
    saved = st.session_state.get(_RESULT_KEY)
    if saved is not None and saved[0] != inputs:
        st.session_state.pop(_RESULT_KEY)
        saved = None
    if st.button("运行轮动回测", key="rot_run", type="primary"):
        st.session_state.pop(_RESULT_KEY, None)
        with st.spinner("按收盘信号与下一组合日开盘撮合…"):
            result = run_rotation(
                source, rule, rebalance_every=interval, config=config, benchmark_code=benchmark_code
            )
        saved = (inputs, result)
        st.session_state[_RESULT_KEY] = saved
    if saved is None:
        st.info("点击运行，以当前规则、资金和基准生成回测。")
        return
    _rotation_results(saved[1], rule, benchmark_name)


def _rotation_results(result: RotationResult, rule: MultiFactorRule, benchmark: str) -> None:
    st.caption(f"回测估值区间 {result.daily[0].day} 至 {result.daily[-1].day}")
    _comparison(result, benchmark)
    try:
        nav, excess = build_rotation_charts(result, benchmark)
        st.plotly_chart(nav, key="rot_nav", width="stretch", theme=None)
        st.plotly_chart(excess, key="rot_excess", width="stretch", theme=None)
        st.plotly_chart(
            build_monthly_heatmap(result.performance),
            key="rot_monthly",
            width="stretch",
            theme=None,
        )
    except QuantPilotError as exc:
        st.warning(f"无法显示图表。{exc}")
    _signals(result, rule)
    _orders(result)
    _ledger(result)


def render_rotation() -> None:
    """Render source-bound multi-factor research without writing to the personal pool."""
    st.header("组合选股与轮动回测")
    source = st.radio("股票池来源", (_SYNTHETIC, _PERSONAL), horizontal=True, key="rot_source")
    try:
        universe = synthetic_universe() if source == _SYNTHETIC else None
        revision: tuple[PoolSummary, ...] = ()
        if universe is not None:
            histories = tuple(member.history for member in universe.members)
            st.info("20 股与宽基均为离线合成数据，用于核对研究流程。")
        elif is_public_demo():
            st.session_state.pop(_RESULT_KEY, None)
            st.info(
                "公开只读演示模式不开放服务端私有 SQLite 股票池，请使用内置 20 股多风格样本池。"
            )
            return
        else:
            histories, revision = _personal_histories()
            if not histories:
                st.session_state.pop(_RESULT_KEY, None)
                st.info(
                    "轮动研究至少需要本机私有股票池中有 2 只已保存日线的证券。"
                    "可在「单股日线筛选」的日线 CSV 或 Tushare 页面导入并显式保存。"
                )
                return
            st.caption(
                f"本机 SQLite 只读 · {len(histories)} 只证券 · 按目前导入版本回看，"
                "因子仅用于信号，个人池无显式公司行动入账。"
            )
        rule = _rule(universe is not None)
        snapshot, backtest = st.tabs(("横截面多因子选股快照", "多股轮动回测与 Alpha 归因"))
        with snapshot:
            _snapshot(histories, rule, universe is not None)
        with backtest:
            _backtest(universe, histories, rule, revision)
    except DecimalException:
        st.session_state.pop(_RESULT_KEY, None)
        st.error("无法计算。请检查设置中的十进制数字及其取值范围。")
    except QuantPilotError as exc:
        st.session_state.pop(_RESULT_KEY, None)
        st.error(f"无法完成本次研究。{exc}")
