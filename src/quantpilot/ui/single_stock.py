"""Session-only indicator and strategy views for complete single-stock bars."""

from dataclasses import replace
from decimal import Decimal, InvalidOperation

import streamlit as st

from quantpilot.analysis_view import AnalysisSession, AnalysisSource
from quantpilot.backtest.contracts import Side
from quantpilot.backtest.single_stock import (
    CorporateAction,
    CostMode,
    OrderStatus,
    PortfolioResult,
    SignalMode,
    SingleStockConfig,
    SingleStockResult,
    StrategyKind,
    run_single_stock_backtest,
)
from quantpilot.data.contracts import DateRange, OHLCVBar
from quantpilot.errors import QuantPilotError
from quantpilot.indicators.contracts import (
    EMAParameters,
    MACDParameters,
    MAParameters,
    RSIParameters,
)
from quantpilot.ui.charts import (
    build_charts,
    build_equity_chart,
    build_monthly_heatmap,
    detail_rows,
)
from quantpilot.ui.indicator_settings import indicator_parameters

_PLOT_CONFIG = {"displaylogo": False, "modeBarButtonsToRemove": ["toImage"]}
_ABOVE = "收盘站上 MA"
_CROSS = "双均线金叉死叉"


def _indicators(source: AnalysisSource, display_count: int) -> None:
    requests = indicator_parameters()
    if requests is None:
        return
    bars = source.data.bars
    display = DateRange(bars[-display_count:][0].trade_date, bars[-1].trade_date)
    session: AnalysisSession = st.session_state.setdefault(
        "_single_stock_indicators", AnalysisSession()
    )
    try:
        view = session.resolve(source, requests)
    except QuantPilotError as exc:
        st.error(f"指标计算失败。{exc}")
        return
    try:
        charts = build_charts(view, display_range=display, show_amount=True)
        charts.price.update_traces(name="K 线", selector={"type": "candlestick"})
        charts.price.update_traces(name="成交量", selector={"name": "Volume · shares"})
        charts.price.update_yaxes(title_text="价格（元/股）", row=1, col=1)
        charts.price.update_yaxes(title_text="成交量（股）", row=2, col=1)
        for request in requests:
            params = request.parameters
            if isinstance(params, MAParameters):
                charts.price.update_traces(name=f"MA({params.window})", selector={"name": "ma.ma"})
            elif isinstance(params, EMAParameters):
                charts.price.update_traces(name=f"EMA({params.span})", selector={"name": "ema.ema"})
            elif isinstance(params, MACDParameters):
                charts.macd.update_layout(
                    title_text=f"MACD({params.fast}, {params.slow}, {params.signal})"
                )
                for component, label in (
                    ("dif", "DIF"),
                    ("signal", "信号线"),
                    ("histogram", "DIF − 信号线"),
                ):
                    charts.macd.update_traces(name=label, selector={"name": f"macd.{component}"})
            elif isinstance(params, RSIParameters):
                charts.rsi.update_layout(
                    title_text=f"Wilder RSI({params.period})", showlegend=False
                )
        for key, figure in (("price", charts.price), ("macd", charts.macd), ("rsi", charts.rsi)):
            figure.update_layout(margin_t=85, title_y=0.98, title_yanchor="top")
            st.plotly_chart(
                figure, key=f"single_{key}", width="stretch", theme=None, config=_PLOT_CONFIG
            )
    except QuantPilotError as exc:
        st.error(f"指标图无法显示。{exc}")
    st.caption(
        "均线、MACD 与 Wilder RSI 使用截至所选日期的完整观测计算，再截取显示范围。"
        "缺失成交额与未满窗口的指标留空。"
    )
    with st.expander("行情与指标明细（原始精度）"):
        st.dataframe(detail_rows(view, display_range=display), hide_index=True)


def _ledger(portfolio: PortfolioResult, standard_costs: bool) -> None:
    st.subheader("逐笔成交")
    if portfolio.trades:
        st.dataframe(
            [
                {
                    "信号日（收盘）": t.signal_day.isoformat(),
                    "成交日（开盘）": t.fill_day.isoformat(),
                    "方向": "买入" if t.side is Side.BUY else "卖出",
                    "股数": t.shares,
                    "开盘价": str(t.open_price),
                    "成交价": str(t.fill_price),
                    "手续费（元）": str(t.fees),
                    **(
                        {
                            "佣金（元）": str(t.commission),
                            "印花税（元）": str(t.stamp_duty),
                            "过户费（元）": str(t.transfer_fee),
                        }
                        if standard_costs
                        else {}
                    ),
                    "滑点成本（元）": str(t.slippage),
                    "成交后现金（元）": str(t.cash_after),
                    "成交后持仓（股）": t.shares_after,
                }
                for t in portfolio.trades
            ],
            hide_index=True,
        )
    else:
        st.info("本段历史没有成交。可在下方核对信号与订单状态。")
    with st.expander("信号与订单状态"):
        statuses = {
            OrderStatus.FILLED: "已成交",
            OrderStatus.INSUFFICIENT_AT_SIGNAL: "收盘资金不足一手",
            OrderStatus.INSUFFICIENT_AT_OPEN: "开盘资金不足，整单未成交",
            OrderStatus.PENDING: "等待下一期开盘",
            OrderStatus.LIMIT_UP_BLOCKED: "开盘触及涨停，买单未成交",
            OrderStatus.LIMIT_DOWN_BLOCKED: "开盘触及跌停，卖单未成交",
        }
        if portfolio.orders:
            st.dataframe(
                [
                    {
                        "信号日（收盘）": order.signal_day.isoformat(),
                        "尝试成交日（开盘）": order.attempt_day.isoformat()
                        if order.attempt_day
                        else None,
                        "方向": "买入" if order.side is Side.BUY else "卖出",
                        "委托股数": order.shares,
                        "信号收盘价": str(order.reference_close),
                        "尝试开盘价": None if order.open_price is None else str(order.open_price),
                        "状态": statuses[order.status],
                    }
                    for order in portfolio.orders
                ],
                hide_index=True,
            )
        else:
            st.write("没有产生委托。")
    with st.expander("每日持仓与现金账本"):
        st.dataframe(
            [
                {
                    "估值日（收盘）": d.day.isoformat(),
                    "收盘价": str(d.close),
                    "持仓（股）": d.shares,
                    "现金（元）": str(d.cash),
                    "市值（元）": str(d.market_value),
                    "净资产（元）": str(d.equity),
                }
                for d in portfolio.daily
            ],
            hide_index=True,
        )
    if portfolio.action_postings:
        with st.expander("开盘前送转与现金分红"):
            st.dataframe(
                [
                    {
                        "除权日": p.action.ex_date.isoformat(),
                        "隔夜股数": p.shares_before,
                        "送转后股数": p.shares_after,
                        "每股原持股红利（元）": str(p.action.cash_dividend_per_share),
                        "入账现金（元）": str(p.cash_dividend),
                    }
                    for p in portfolio.action_postings
                ],
                hide_index=True,
            )


def _performance(portfolio: PortfolioResult) -> None:
    stats = portfolio.performance
    st.caption("按每年 252 个观测期折算，波动率用样本标准差。卖出胜率和盈亏比仅统计已清仓交易。")
    for items in (
        (
            ("年化收益率", stats.annualized_return, ".2%"),
            ("年化波动率", stats.annualized_volatility, ".2%"),
            ("Sharpe Ratio", stats.sharpe_ratio, ".3f"),
        ),
        (
            ("Calmar Ratio", stats.calmar_ratio, ".3f"),
            ("卖出结算胜率", stats.win_rate, ".2%"),
            ("盈亏比", stats.profit_loss_ratio, ".3f"),
        ),
    ):
        for col, (label, value, fmt) in zip(st.columns(3), items, strict=True):
            col.metric(label, "—" if value is None else format(value, fmt))
    try:
        st.plotly_chart(
            build_monthly_heatmap(stats),
            key="single_monthly",
            width="stretch",
            theme=None,
            config=_PLOT_CONFIG,
        )
    except QuantPilotError as exc:
        st.warning(f"月度收益热力图无法显示。{exc}")


def _action_comparison(
    bars: tuple[OHLCVBar, ...],
    factors: tuple[Decimal, ...],
    actions: tuple[CorporateAction, ...],
    selected: SingleStockResult,
) -> None:
    config = selected.config
    rows = []
    for label, mode, events in (
        ("原始均线 · 忽略权益", SignalMode.RAW, ()),
        ("原始均线 · 显式入账", SignalMode.RAW, actions),
        ("动态前复权均线 · 显式入账", SignalMode.DYNAMIC_QFQ, actions),
    ):
        result = (
            selected
            if mode is config.signal_mode and events == actions
            else run_single_stock_backtest(
                bars,
                replace(config, signal_mode=mode),
                adj_factors=factors,
                corporate_actions=events,
            )
        )
        book = result.strategy
        for event in actions:
            day = next(d for d in book.daily if d.day == event.ex_date)
            order = next((o for o in book.orders if o.signal_day == day.day), None)
            trade = next((t for t in book.trades if t.signal_day == day.day), None)
            rows.append(
                {
                    "信号与账本": label,
                    "除权日": day.day.isoformat(),
                    "除权日持股": day.shares,
                    "除权日净资产（元）": str(day.equity),
                    "收盘委托": "—"
                    if order is None
                    else "卖出"
                    if order.side is Side.SELL
                    else "买入",
                    "该委托成交日": trade.fill_day.isoformat() if trade else "—",
                    "期末净资产（元）": str(book.final_equity),
                }
            )
    st.subheader("除权日策略对比")
    st.dataframe(rows, hide_index=True)


def _backtest(
    bars: tuple[OHLCVBar, ...],
    adj_factors: tuple[Decimal, ...] | None,
    corporate_actions: tuple[CorporateAction, ...],
) -> None:
    st.caption(f"回测区间 {bars[0].trade_date} 至 {bars[-1].trade_date} · {len(bars)} 期不复权日线")
    choice = st.radio("策略", (_ABOVE, _CROSS), horizontal=True, key="bt_strategy")
    window, fast, slow = 20, 5, 20
    if choice == _ABOVE:
        window = st.number_input("策略 MA 周期", 1, 500, 20, key="bt_window")
        st.caption("收盘价高于 MA 时尝试买入，回到或跌破 MA 时卖出。")
    else:
        left, right = st.columns(2)
        fast = left.number_input("策略快均线", 1, 499, 5, key="bt_fast")
        slow = right.number_input("策略慢均线", 2, 500, 20, key="bt_slow")
        st.caption("快线上穿慢线时买入，下穿时卖出。首个可比较窗口以前保持空仓。")
    with st.expander("A 股撮合与绩效设置"):
        standard = (
            st.radio("成本模式", ("统一双向费率", "A 股标准"), horizontal=True, key="bt_cost_mode")
            == "A 股标准"
        )
        commission, minimum, stamp, transfer = "1.5", "5.00", "5.0", ""
        if standard:
            left, right = st.columns(2)
            commission = left.text_input("双向佣金（bps）", commission, key="bt_commission")
            minimum = right.text_input("单笔最低佣金（元）", minimum, key="bt_minimum")
            stamp = left.text_input("卖出印花税（bps）", stamp, key="bt_stamp")
            transfer = right.text_input(
                "双向过户费（bps）", key="bt_transfer", placeholder="留空按市场，沪市默认 0.1"
            )
        limits = st.checkbox("启用开盘涨跌停拒单", key="bt_limits")
        advanced = st.checkbox("显示专业绩效与月度收益热力图", key="bt_performance")
        rf = st.text_input("年化无风险利率（小数，0.02 表示 2%）", "0", key="bt_rf")
    dynamic = False
    if adj_factors is not None:
        dynamic = (
            st.radio(
                "均线信号价格", ("不复权", "时点动态前复权"), horizontal=True, key="bt_signal_mode"
            )
            == "时点动态前复权"
        )
        if not corporate_actions:
            st.caption("因子仅用于信号；账本按原始行情及已提供的公司行动估值。")
    a, b, c = st.columns(3)
    cash = a.text_input("初始资金（元）", "100000.00", key="bt_cash")
    fee = "10" if standard else b.text_input("双向手续费率（bps）", "10", key="bt_fee")
    slip = c.text_input("单边滑点（bps）", "10", key="bt_slip")
    st.caption(
        "收盘后发出信号，按当时资金、费用和每手 100 股确定数量。下一条日线开盘整单撮合，"
        "跳空后资金不足则整单取消。买入持有从首日收盘开始，空仓时逐日尝试，首次买入后持有到底。"
        "手续费和滑点固定，1 bp = 0.01%。按收盘估值，期末持仓保留。"
        + (
            "假设开盘可足额成交，未模拟涨跌停、实盘冲击成本、分红或拆股。历史模拟不构成投资建议。"
            if not limits and not corporate_actions
            else "开盘按所选约束撮合，公司行动按显式记录入账。历史模拟不构成投资建议。"
        )
    )
    try:
        if fast >= slow:
            st.error("策略快均线周期须小于慢均线周期。")
            return
        config = SingleStockConfig(
            strategy=StrategyKind.ABOVE_MA if choice == _ABOVE else StrategyKind.MA_CROSS,
            ma_window=window,
            fast_window=fast,
            slow_window=slow,
            initial_cash=Decimal(cash.strip()),
            fee_bps=Decimal(fee.strip()),
            slippage_bps=Decimal(slip.strip()),
            cost_mode=CostMode.A_SHARE_STANDARD if standard else CostMode.SYMMETRIC_BPS,
            commission_bps=Decimal(commission.strip()),
            minimum_commission=Decimal(minimum.strip()),
            stamp_duty_bps=Decimal(stamp.strip()),
            transfer_fee_bps=Decimal(transfer.strip()) if transfer.strip() else None,
            enforce_price_limits=limits,
            annual_risk_free_rate=Decimal(rf.strip()),
            signal_mode=SignalMode.DYNAMIC_QFQ if dynamic else SignalMode.RAW,
        )
        result = run_single_stock_backtest(
            bars, config, adj_factors=adj_factors, corporate_actions=corporate_actions
        )
        if corporate_actions and adj_factors is not None:
            _action_comparison(bars, adj_factors, corporate_actions, result)
    except (InvalidOperation, QuantPilotError) as exc:
        st.error(
            "无法回测。请检查日线与参数。资金应为正数且精确到分，"
            f"费率和滑点须在 0 至 1000 bps 之间。{exc}"
        )
        return
    try:
        st.plotly_chart(
            build_equity_chart(result),
            key="single_equity",
            width="stretch",
            theme=None,
            config=_PLOT_CONFIG,
        )
    except QuantPilotError as exc:
        st.warning(f"净值曲线无法显示。{exc}")
    book = st.radio("绩效与账本", ("策略", "买入持有"), key="bt_book", horizontal=True)
    portfolio = result.strategy if book == "策略" else result.benchmark
    for col, label, value in zip(
        st.columns(5),
        ("总收益率", "最大回撤", "成交笔数", "累计手续费（元）", "累计滑点（元）"),
        (
            f"{portfolio.total_return:.2%}",
            f"{portfolio.max_drawdown:.2%}",
            str(portfolio.trade_count),
            str(portfolio.total_fees),
            str(portfolio.total_slippage),
        ),
        strict=True,
    ):
        col.metric(label, value)
    if advanced:
        _performance(portfolio)
    _ledger(portfolio, standard)


def show_single_stock(
    source: AnalysisSource,
    display_count: int,
    *,
    adj_factors: tuple[Decimal, ...] | None = None,
    corporate_actions: tuple[CorporateAction, ...] = (),
) -> None:
    """Render both research views for the same nonempty as-of prefix in local memory."""
    technical, strategy = st.tabs(("K 线与指标", "策略回测"))
    with technical:
        _indicators(source, display_count)
    with strategy:
        _backtest(source.data.bars, adj_factors, corporate_actions)
