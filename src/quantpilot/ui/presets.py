"""Personal watchlist controls; market and research data never enter the preferences store."""

import os
import sqlite3
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import streamlit as st

from quantpilot.errors import QuantPilotError
from quantpilot.screener.preferences import WatchlistPreset, load_presets, save_preset
from quantpilot.ui.mode import is_public_demo


def _path() -> Path:
    directory = os.environ.get("QUANTPILOT_WATCHLIST_DIR")
    root = Path(directory) if directory else Path.home() / ".quantpilot" / "preferences"
    if not root.is_absolute():
        raise ValueError("QUANTPILOT_WATCHLIST_DIR 须为绝对路径。")
    return root / "watchlists.sqlite3"


def _load(preset: WatchlistPreset) -> None:
    # Streamlit invokes callbacks from a previous render before rerunning the app.
    if is_public_demo():
        return
    st.session_state.update(
        watch_symbols="，".join(preset.codes),
        watch_date=preset.day,
        watch_cutoff=preset.cutoff.isoformat(),
        watch_threshold=str(preset.threshold),
        preset_name=preset.name,
        loaded_preset=preset,
        watch_filter="全部",
        watch_detail=None,
    )


def preset_picker() -> None:
    if is_public_demo():
        return
    try:
        presets = load_presets(_path())
    except (OSError, ValueError, QuantPilotError) as exc:
        st.sidebar.error(f"读取失败。{exc}")
        return
    if presets:
        by_name = {p.name: p for p in presets}
        choice = st.sidebar.selectbox("本机已存自选池", tuple(by_name), key="preset_choice")
        st.sidebar.button("载入名单和参数", on_click=_load, args=(by_name[choice],))


def preset_save(codes: tuple[str, ...], day: date, cutoff: datetime, threshold: Decimal) -> None:
    if is_public_demo():
        return
    with st.sidebar.expander("保存到本机"):
        name = st.text_input("自选池名称", key="preset_name").strip()
        st.caption("仅保存名称、代码、筛选日期、截止时点和门槛。")
        if st.button("保存自选池", key="preset_save"):
            try:
                preset = WatchlistPreset(name, codes, day, cutoff, threshold)
                previous = st.session_state.get("loaded_preset")
                if previous is not None and previous.name != name:
                    previous = None
                save_preset(_path(), preset, previous)
            except (OSError, ValueError, sqlite3.Error, QuantPilotError) as exc:
                st.error(f"保存失败。{exc}")
            else:
                st.session_state["loaded_preset"] = preset
                st.session_state["preset_saved"] = name
                st.rerun()
