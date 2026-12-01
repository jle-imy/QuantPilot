"""Shared session-local controls for the indicator engine."""

import streamlit as st

from quantpilot.errors import QuantPilotError
from quantpilot.indicators.contracts import (
    EMAParameters,
    EMASeed,
    IndicatorName,
    IndicatorRequest,
    MACDParameters,
    MAParameters,
    RSIParameters,
)


def indicator_parameters() -> tuple[IndicatorRequest, ...] | None:
    with st.sidebar.form("indicator_parameters"):
        st.subheader("计算定义")
        ma = st.number_input("MA 窗口", 1, 500, 5, key="ma_window")
        ema = st.number_input("EMA 周期", 1, 500, 12, key="ema_span")
        seed = st.selectbox("EMA 初始化", ["first", "sma"], key="ema_seed")
        fast = st.number_input("MACD 快线", 1, 499, 12, key="macd_fast")
        slow = st.number_input("MACD 慢线", 2, 500, 26, key="macd_slow")
        signal = st.number_input("MACD 信号周期", 1, 500, 9, key="macd_signal")
        macd_seed = st.selectbox("MACD 初始化", ["first", "sma"], key="macd_seed")
        rsi = st.number_input("RSI 周期", 1, 500, 14, key="rsi_period")
        submitted = st.form_submit_button("应用计算参数", type="primary")
    if submitted or "_analysis_requests" not in st.session_state:
        try:
            requests = (
                IndicatorRequest(IndicatorName.MA, MAParameters(int(ma))),
                IndicatorRequest(IndicatorName.EMA, EMAParameters(int(ema), EMASeed(seed))),
                IndicatorRequest(
                    IndicatorName.MACD,
                    MACDParameters(int(fast), int(slow), int(signal), EMASeed(macd_seed)),
                ),
                IndicatorRequest(IndicatorName.RSI, RSIParameters(int(rsi))),
            )
        except QuantPilotError as exc:
            st.session_state["_parameter_error"] = f"参数无效：快线必须小于慢线。{exc}"
        else:
            st.session_state["_analysis_requests"] = requests
            st.session_state.pop("_parameter_error", None)
    if "_parameter_error" in st.session_state:
        st.error(st.session_state["_parameter_error"])
        return None
    value: tuple[IndicatorRequest, ...] = st.session_state["_analysis_requests"]
    return value
