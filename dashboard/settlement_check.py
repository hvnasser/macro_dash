"""Settlement-collection check shown on the DI and Update Data pages."""

import pandas as pd
import streamlit as st

from data_pipeline.di_status import EXPECTED_TIME, fix_settlements, settlement_status

_MSG_KEY = "settlement_fix_msg"


@st.cache_data(ttl=300, show_spinner=False)
def _status():
    return settlement_status()


def _d(d) -> str:
    return f"{d:%d/%m}"


def _problems(s) -> list[str]:
    out = []
    if s.missing_raw:
        out.append("missing " + ", ".join(_d(d) for d in reversed(s.missing_raw)))
    if s.missing_vertices:
        out.append("curve not built " + ", ".join(_d(d) for d in reversed(s.missing_vertices)))
    if s.partial:
        out.append("partial " + ", ".join(f"{_d(d)} ({s.raw_counts[d.isoformat()]} contracts)" for d in s.partial))
    return out


def _fix_button(s, key: str):
    if st.button(f"⬇️ Download missing settlements ({len(s.to_fix)} day(s))", key=key):
        with st.spinner("Downloading from B3…"):
            r = fix_settlements(s)
        parts = [f"saved {', '.join(r['saved'])}" if r["saved"] else "",
                 f"curves rebuilt {', '.join(r['rebuilt'])}" if r["rebuilt"] else "",
                 f"not published by B3: {', '.join(r['not_published'])}" if r["not_published"] else "",
                 f"failed: {r['failed']}" if r["failed"] else ""]
        st.session_state[_MSG_KEY] = " · ".join(p for p in parts if p) or "Nothing to download."
        st.cache_data.clear()
        st.rerun()


def _flash():
    if msg := st.session_state.pop(_MSG_KEY, None):
        st.info(msg)


def render_badge(key: str = "badge"):
    """One-line status; shows a fix button only when something is wrong."""
    _flash()
    try:
        s = _status()
    except Exception as e:
        st.warning(f"Could not check settlements: {e}")
        return
    if s.ok:
        n = s.raw_counts.get(s.expected.isoformat(), 0)
        st.success(f"✅ Settlements up to date — last: {_d(s.expected)} ({n} contracts)")
        return
    c1, c2 = st.columns([3, 1])
    c1.warning(f"⚠️ DI settlements: {' · '.join(_problems(s))}")
    with c2:
        _fix_button(s, key)


def render_panel():
    """Per-day table for the last 10 trading days plus the fix button."""
    _flash()
    try:
        s = _status()
    except Exception as e:
        st.error(f"Could not check settlements: {e}")
        return
    st.caption(
        f"Last {len(s.days)} B3 trading days. Today counts only after {EXPECTED_TIME:%H:%M} BRT "
        f"(B3 publishes ~18:30–20:00). Checked {s.checked_at:%d/%m %H:%M} BRT."
    )

    def status(d):
        if d in s.missing_raw:
            return "❌ missing"
        if d in s.missing_vertices:
            return "⚠️ curve not built"
        if d in s.partial:
            return "⚠️ partial download"
        return "✅ ok"

    tbl = pd.DataFrame([{
        "Date": d.isoformat(),
        "Raw contracts": s.raw_counts.get(d.isoformat(), 0),
        "Curve vertices": s.vertex_counts.get(d.isoformat(), 0),
        "Status": status(d),
    } for d in reversed(s.days)])
    st.dataframe(tbl, hide_index=True, width="stretch")
    if s.ok:
        st.success("All settlements collected.")
    else:
        _fix_button(s, "panel-fix")
