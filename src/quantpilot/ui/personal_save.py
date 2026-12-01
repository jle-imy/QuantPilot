"""Explicit opt-in at the boundary between a single-stock session and local storage."""

import os
from collections.abc import Mapping
from datetime import date, datetime
from pathlib import Path

import streamlit as st

from quantpilot.errors import DataValidationError, QuantPilotError
from quantpilot.screener.personal_store import PersonalPoolStore
from quantpilot.screener.service import DailyHistory
from quantpilot.ui.mode import is_public_demo as is_public_demo


def personal_store() -> PersonalPoolStore:
    if is_public_demo():
        raise DataValidationError("公开只读演示模式已禁用本机私有股票池读写。")
    root_setting = os.environ.get("QUANTPILOT_PROJECT_ROOT")
    if root_setting:
        root = Path(root_setting)
        if not root.is_absolute():
            raise DataValidationError("QUANTPILOT_PROJECT_ROOT 须为绝对路径。")
    else:
        checkout = Path(__file__).resolve().parents[3]
        root = checkout if (checkout / "pyproject.toml").is_file() else Path.cwd()
    return PersonalPoolStore(root / "data" / "personal" / "market.sqlite3")


def offer_save(
    history: DailyHistory,
    kind: str,
    received_at: datetime,
    receipts: Mapping[date, datetime] | None = None,
) -> None:
    if is_public_demo():
        return
    with st.expander("保存到本机私有股票池"):
        if any(row.bar is None for row in history.rows):
            st.caption("本机股票池需要完整 OHLCV，四列日线可在当前会话中查看。")
            return
        confirmed = st.checkbox("确认仅用于本人本机非商业研究", key=f"{kind}_consent")
        st.caption(f"保存当前 {history.code} 已取得的全部 {len(history.rows)} 条观测。")
        if (
            st.button(
                "将当前股票行情存入本机私有股票池", disabled=not confirmed, key=f"{kind}_save"
            )
            and confirmed
        ):
            try:
                count = personal_store().append(history, kind, received_at, receipts=receipts)
            except QuantPilotError as exc:
                st.error(str(exc))
            else:
                st.success(f"已保存至本机股票池，本次新增 {count} 条。")
