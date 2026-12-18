"""
DI Curve Dashboard — Brazilian Interbank Yield Curve
=====================================================
"""

import os
import sys
from datetime import date, timedelta

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from dashboard.live_store import live_store
from dashboard.settlement_check import render_badge
from data_pipeline.di_curve import load_available_dates, load_curve_from_db, run_pipeline
from data_pipeline.di_live import build_live_curve, fetch_live_quotes, quote_time

st.set_page_config(page_title="DI Curve", layout="wide")

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

# Brazilian DI contract month letter → calendar month
_MONTH_LETTERS = {
    "F": 1, "G": 2, "H": 3, "J": 4, "K": 5, "M": 6,
    "N": 7, "Q": 8, "U": 9, "V": 10, "X": 11, "Z": 12,
}

def _expiry_month(contract_code: str) -> int | None:
    """Return the calendar month from a DI1 contract code (e.g. 'DI1F26' → 1)."""
    try:
        return _MONTH_LETTERS.get(contract_code[3])
    except (IndexError, TypeError):
        return None


def _add_pct(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    if "rate_252" in df.columns:
        df["rate_pct"] = pd.to_numeric(df["rate_252"], errors="coerce") * 100
    if "forward_rate" in df.columns:
        df["fwd_pct"] = pd.to_numeric(df["forward_rate"], errors="coerce") * 100
    return df


def _load(date_str: str | None) -> pd.DataFrame:
    if not date_str:
        return pd.DataFrame()
    df = load_curve_from_db(date.fromisoformat(date_str))
    return _add_pct(df) if not df.empty else df


def _find_date_before(available: list[str], ref: str, bdays: int) -> str | None:
    """Return the closest available date that is >= bdays before ref."""
    ref_dt = date.fromisoformat(ref)
    # approximate: use calendar days (5 bdays ≈ 7 cal days, 1 bday ≈ 1-3 cal days)
    approx_target = (ref_dt - timedelta(days=bdays * 1.6)).isoformat()
    candidates = [d for d in available if d < ref and d <= approx_target]
    return candidates[0] if candidates else None


CHART_TEMPLATE = "plotly_dark"
COLOR_MAIN = "#00C8FF"
COLOR_COMP = "#FF9F43"
DASH_COMP = "dot"
COLOR_D1 = "#A0A0A0"


def _curve_trace(df: pd.DataFrame, y_col: str, label: str, color: str,
                 width: float = 2.5, dash: str = "solid", size: int = 6) -> go.Scatter:
    return go.Scatter(
        x=df["contract_code"].map(_short_code),
        y=df[y_col],
        mode="lines+markers",
        name=label,
        line=dict(color=color, width=width, dash=dash),
        marker=dict(size=size, color=color),
        hovertemplate=(
            "<b>%{x}</b><br>"
            "DU: %{customdata[0]}<br>"
            "Rate: %{y:.3f}%<extra></extra>"
        ),
        customdata=df[["du"]].values,
    )


def _short_code(contract_code: str) -> str:
    """Strip 'DI1' prefix: 'DI1J26' → 'J26'."""
    return contract_code[3:] if contract_code.startswith("DI1") else contract_code


def _filtered_trace(df: pd.DataFrame, y_col: str, label: str, color: str,
                    width: float = 2.5, dash: str = "solid", size: int = 7) -> go.Scatter:
    """Line+marker trace for filtered charts (3/4/5) using short contract code on x-axis."""
    x = df["contract_code"].map(_short_code)
    return go.Scatter(
        x=x,
        y=df[y_col],
        mode="lines+markers",
        name=label,
        line=dict(color=color, width=width, dash=dash),
        marker=dict(size=size, color=color),
        hovertemplate=(
            "<b>%{x}</b><br>"
            "DU: %{customdata[0]}<br>"
            "Rate: %{y:.3f}%<extra></extra>"
        ),
        customdata=df[["du"]].values,
    )


def _layout(title: str, x_title: str, y_title: str, height: int = 400) -> dict:
    return dict(
        title=title,
        xaxis_title=x_title,
        yaxis_title=y_title,
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
        hovermode="x unified",
        template=CHART_TEMPLATE,
        height=height,
        margin=dict(t=60, b=40),
    )


# ---------------------------------------------------------------------------
# Sidebar
# ---------------------------------------------------------------------------
st.sidebar.header("DI Curve")
store = live_store()

available_dates = load_available_dates()
latest_date = available_dates[0] if available_dates else None

mode = st.sidebar.radio("Main curve", ["Live (B3, ~15 min delay)", "Last settlement"])
live = mode.startswith("Live")

st.title("Curva DI — Brazilian Interbank Yield Curve")
render_badge("di-fix")

if live:
    c1, c2 = st.columns([1, 4])
    if c1.button("🔄 Update live quotes", type="primary"):
        with st.spinner("Fetching B3 quotes…"):
            quotes, trade_date, fetched_at = fetch_live_quotes()
        if quotes.empty:
            c2.warning(f"No live quotes from B3 at {fetched_at:%H:%M} BRT (market opens ~09:16).")
        else:
            store.update(quotes=quotes, trade_date=trade_date, fetched_at=fetched_at,
                         editor_ver=store.get("editor_ver", 0) + 1)
    if store["quotes"] is None:
        st.info("No live snapshot yet — click **Update live quotes**. Showing the last settlement meanwhile.")
        live = False
    else:
        qt, ft = quote_time(store["fetched_at"]), store["fetched_at"]
        c2.markdown(
            f"**Live** — B3 quotes as of **~{qt:%H:%M} BRT** on {store['trade_date']:%d/%m/%Y} "
            f"(fetched {ft:%H:%M}, ~15-min delay) · {len(store['overrides'])} manual rate(s)"
        )

if not live and not available_dates:
    st.info("No settlement data yet. Use the button below to fetch from B3.")
    if st.button("Run Pipeline"):
        with st.spinner("Fetching…"):
            run_pipeline()
        st.rerun()
    st.stop()

if live:
    ref_iso = store["trade_date"].isoformat()
    main_label = f"Live {quote_time(store['fetched_at']):%H:%M}"
    past_dates = [d for d in available_dates if d < ref_iso]
else:
    ref_iso = latest_date
    main_label = latest_date
    past_dates = available_dates[1:]

compare_date = st.sidebar.selectbox(
    "Compare with date",
    options=["(none)"] + [d for d in available_dates if d != main_label],
    index=0,
)
compare_date = None if compare_date == "(none)" else compare_date

st.sidebar.divider()
with st.sidebar.expander("Update data"):
    if st.button("Run pipeline (latest biz day)"):
        with st.spinner("Fetching from B3…"):
            df_new = run_pipeline()
        if df_new.empty:
            st.warning("No data returned.")
        else:
            st.success(f"{len(df_new)} vertices saved.")
            st.rerun()

# ---------------------------------------------------------------------------
# Load data
# ---------------------------------------------------------------------------
if live:
    df_main = _add_pct(build_live_curve(store["quotes"], store["trade_date"], store["overrides"]))
else:
    df_main = _load(latest_date)
df_comp = _load(compare_date) if compare_date else pd.DataFrame()

# For the delta table: D-1 = last settlement before the main curve, D-1W ≈ 5 biz days before
prev_1d_date = past_dates[0] if past_dates else None
prev_1w_date = _find_date_before(available_dates, ref_iso, bdays=5)

df_1d = _load(prev_1d_date)
df_1w = _load(prev_1w_date)

if df_main.empty:
    st.error(f"No curve data for {main_label}.")
    st.stop()

# ---------------------------------------------------------------------------
# Page header
# ---------------------------------------------------------------------------
st.caption(
    f"Main curve: **{main_label}**"
    + (f"   |   Comparing with: **{compare_date}**" if compare_date else "")
)

# ---------------------------------------------------------------------------
# Live quotes & manual rates
# ---------------------------------------------------------------------------
if live:
    n_manual = len(store["overrides"])
    with st.expander(f"Live quotes & manual rates ({n_manual} manual)", expanded=n_manual > 0):
        q = store["quotes"]
        ed = pd.DataFrame({
            "Contract": q["contract_code"].map(_short_code),
            "DU": q["du"],
            "Last (%)": q["last_rate"] * 100,
            "Bid (%)": q["bid_rate"] * 100,
            "Ask (%)": q["ask_rate"] * 100,
            "Prev settle (%)": q["prev_settle"] * 100,
            "Volume": q["volume"],
            "B3 rate (%)": q["b3_rate"] * 100,
            "Source": q["b3_source"],
            "Manual rate (%)": q["contract_code"].map(store["overrides"]) * 100,
        })
        with st.form("manual_rates"):
            edited = st.data_editor(
                ed, hide_index=True, width="stretch", key=f"manual-{store.get('editor_ver', 0)}",
                disabled=[c for c in ed.columns if c != "Manual rate (%)"],
                column_config={
                    "Manual rate (%)": st.column_config.NumberColumn(
                        help="Type a rate (% a.a.) to override B3's rate for this contract. Leave blank to use B3.",
                        format="%.3f", min_value=0.0, max_value=100.0),
                    **{c: st.column_config.NumberColumn(format="%.3f")
                       for c in ("Last (%)", "Bid (%)", "Ask (%)", "Prev settle (%)", "B3 rate (%)")},
                },
            )
            apply_col, clear_col, _ = st.columns([1, 1, 4])
            applied = apply_col.form_submit_button("Apply manual rates", type="primary")
            cleared = clear_col.form_submit_button("Clear all manual rates")
        if applied or cleared:
            if cleared:
                store["overrides"] = {}
            else:
                manual = edited["Manual rate (%)"]
                codes = q["contract_code"]
                store["overrides"] = {c: v / 100 for c, v in zip(codes, manual) if pd.notna(v)}
            store["editor_ver"] = store.get("editor_ver", 0) + 1
            st.rerun()
        st.caption(
            "B3 rate = last trade if the contract traded today, else bid/ask mid, else previous settlement. "
            "Manual rates override it, stay after each quote update, and feed the curve and COPOM pricing."
        )

# Quick metrics
m1, m2, m3, m4, m5 = st.columns(5)
def _metric(col, label, df, du_max=None, du_min=None, idx=None):
    mask = pd.Series(True, index=df.index)
    if du_min is not None:
        mask &= df["du"] >= du_min
    if du_max is not None:
        mask &= df["du"] <= du_max
    sub = df[mask]
    row = sub.iloc[idx if idx is not None else 0] if not sub.empty else df.iloc[0]
    col.metric(label, f"{row['rate_pct']:.2f}%", help=f"{row['contract_code']} · DU {row['du']}")

_metric(m1, "Short (≤3M)",  df_main, du_max=63)
_metric(m2, "6M",           df_main, du_min=100, du_max=150)
_metric(m3, "1Y",           df_main, du_min=230, du_max=280)
_metric(m4, "2Y",           df_main, du_min=480, du_max=540)
_metric(m5, "Long end",     df_main, idx=-1)

st.divider()

# ---------------------------------------------------------------------------
# Delta table
# ---------------------------------------------------------------------------
st.subheader(f"Rates & Deltas — {main_label}")

def _merge_delta(base: pd.DataFrame, other: pd.DataFrame, suffix: str) -> pd.DataFrame:
    """Left-join base with other on contract_code, add a bps delta column."""
    if other.empty:
        base[f"Δ {suffix} (bps)"] = None
        return base
    merged = base.merge(
        other[["contract_code", "rate_pct"]].rename(columns={"rate_pct": f"_r_{suffix}"}),
        on="contract_code",
        how="left",
    )
    merged[f"Δ {suffix} (bps)"] = (
        (merged["rate_pct"] - merged[f"_r_{suffix}"]) * 100
    ).round(1)
    return merged.drop(columns=[f"_r_{suffix}"])


tbl = df_main[["contract_code", "expiry_date", "du", "rate_pct", "fwd_pct"]].copy()
tbl = tbl.rename(columns={
    "contract_code": "Contract",
    "expiry_date":   "Expiry",
    "du":            "DU",
    "rate_pct":      "Spot Rate (%)",
    "fwd_pct":       "Fwd Rate (%)",
})
if "source" in df_main:
    tbl["Source"] = df_main["source"].values

# Add delta columns
tbl_work = df_main[["contract_code", "rate_pct"]].copy()
tbl_work = _merge_delta(tbl_work, df_1d, f"1D vs {prev_1d_date or '—'}")
tbl_work = _merge_delta(tbl_work, df_1w, f"1W vs {prev_1w_date or '—'}")
if compare_date:
    tbl_work = _merge_delta(tbl_work, df_comp, f"vs {compare_date}")

delta_cols = [c for c in tbl_work.columns if "Δ" in c]
tbl = tbl.merge(tbl_work[["contract_code"] + delta_cols], left_on="Contract", right_on="contract_code")
tbl = tbl.drop(columns=["contract_code"])

# Colour positive (rates went up) red, negative green — market convention
def _colour_delta(val):
    if pd.isna(val):
        return ""
    return "color: #FF6B6B" if val > 0 else ("color: #51CF66" if val < 0 else "")

fmt = {"Spot Rate (%)": "{:.3f}", "Fwd Rate (%)": "{:.3f}"}
for col in delta_cols:
    fmt[col] = "{:+.1f}"

styled = (
    tbl.style
    .format(fmt, na_rep="—")
    .map(_colour_delta, subset=delta_cols)
)

st.dataframe(styled, width="stretch", height=600)

st.caption(
    "Deltas in basis points (bps). "
    "Red = rates moved up · Green = rates moved down. "
    f"1D reference: {prev_1d_date or 'N/A'} · "
    f"1W reference: {prev_1w_date or 'N/A'}."
    + (" Source: trade / mid (bid-ask) / prev_settle / manual." if live else "")
)

st.divider()

# ---------------------------------------------------------------------------
# Chart 1 & 2 — full spot and full forward curves
# ---------------------------------------------------------------------------
df_d1 = df_1d[df_1d["contract_code"].isin(df_main["contract_code"])] if not df_1d.empty else df_1d
d1_label = f"D-1 settle {prev_1d_date}"
c1, c2 = st.columns(2)

with c1:
    fig1 = go.Figure()
    fig1.add_trace(_curve_trace(df_main, "rate_pct", main_label, COLOR_MAIN))
    if not df_d1.empty:
        fig1.add_trace(_curve_trace(df_d1, "rate_pct", d1_label, COLOR_D1, width=2, dash="dash", size=4))
    if not df_comp.empty:
        fig1.add_trace(_curve_trace(df_comp, "rate_pct", compare_date, COLOR_COMP,
                                    width=1.5, dash=DASH_COMP, size=5))
    fig1.update_layout(**_layout(
        f"① Spot Zero-Coupon Curve — {main_label}",
        "Contract", "Rate (% a.a.)", height=420,
    ))
    st.plotly_chart(fig1, width="stretch")

with c2:
    fig2 = go.Figure()
    fig2.add_trace(_curve_trace(df_main, "fwd_pct", main_label, COLOR_MAIN))
    if not df_d1.empty:
        fig2.add_trace(_curve_trace(df_d1, "fwd_pct", d1_label, COLOR_D1, width=2, dash="dash", size=4))
    if not df_comp.empty and "fwd_pct" in df_comp.columns:
        fig2.add_trace(_curve_trace(df_comp, "fwd_pct", compare_date, COLOR_COMP,
                                    width=1.5, dash=DASH_COMP, size=5))
    fig2.update_layout(**_layout(
        f"② Full Forward Rate Curve — {main_label}",
        "Contract", "Forward Rate (% a.a.)", height=420,
    ))
    st.plotly_chart(fig2, width="stretch")

# ---------------------------------------------------------------------------
# Charts 3, 4, 5 — quarterly / semester / annual forward rates
# ---------------------------------------------------------------------------

def _filter_by_months(df: pd.DataFrame, months: list[int]) -> pd.DataFrame:
    df = df.copy()
    df["_month"] = pd.to_datetime(df["expiry_date"]).dt.month
    return df[df["_month"].isin(months)].drop(columns=["_month"]).reset_index(drop=True)

# Jan=1, Apr=4, Jul=7, Oct=10
quarterly_months  = [1, 4, 7, 10]
semester_months   = [1, 7]
annual_months     = [1]

df_q  = _filter_by_months(df_main, quarterly_months)
df_s  = _filter_by_months(df_main, semester_months)
df_a  = _filter_by_months(df_main, annual_months)

df_q_c = _filter_by_months(df_comp, quarterly_months) if not df_comp.empty else pd.DataFrame()
df_s_c = _filter_by_months(df_comp, semester_months)  if not df_comp.empty else pd.DataFrame()
df_a_c = _filter_by_months(df_comp, annual_months)    if not df_comp.empty else pd.DataFrame()

df_q_d1 = _filter_by_months(df_d1, quarterly_months) if not df_d1.empty else pd.DataFrame()
df_s_d1 = _filter_by_months(df_d1, semester_months)  if not df_d1.empty else pd.DataFrame()
df_a_d1 = _filter_by_months(df_d1, annual_months)    if not df_d1.empty else pd.DataFrame()

c3, c4, c5 = st.columns(3)

with c3:
    fig3 = go.Figure()
    if not df_q.empty:
        fig3.add_trace(_filtered_trace(df_q, "fwd_pct", main_label, COLOR_MAIN))
    if not df_q_d1.empty:
        fig3.add_trace(_filtered_trace(df_q_d1, "fwd_pct", d1_label, COLOR_D1, width=2, dash="dash", size=4))
    if not df_q_c.empty:
        fig3.add_trace(_filtered_trace(df_q_c, "fwd_pct", compare_date, COLOR_COMP,
                                       width=1.5, dash=DASH_COMP, size=5))
    fig3.update_layout(**_layout(
        "③ Quarterly Fwd (Jan/Apr/Jul/Oct)", "Contract", "Forward Rate (% a.a.)", height=380,
    ))
    st.plotly_chart(fig3, width="stretch")

with c4:
    fig4 = go.Figure()
    if not df_s.empty:
        fig4.add_trace(_filtered_trace(df_s, "fwd_pct", main_label, COLOR_MAIN))
    if not df_s_d1.empty:
        fig4.add_trace(_filtered_trace(df_s_d1, "fwd_pct", d1_label, COLOR_D1, width=2, dash="dash", size=4))
    if not df_s_c.empty:
        fig4.add_trace(_filtered_trace(df_s_c, "fwd_pct", compare_date, COLOR_COMP,
                                       width=1.5, dash=DASH_COMP, size=5))
    fig4.update_layout(**_layout(
        "④ Semester Fwd (Jan/Jul)", "Contract", "Forward Rate (% a.a.)", height=380,
    ))
    st.plotly_chart(fig4, width="stretch")

with c5:
    fig5 = go.Figure()
    if not df_a.empty:
        fig5.add_trace(_filtered_trace(df_a, "fwd_pct", main_label, COLOR_MAIN))
    if not df_a_d1.empty:
        fig5.add_trace(_filtered_trace(df_a_d1, "fwd_pct", d1_label, COLOR_D1, width=2, dash="dash", size=4))
    if not df_a_c.empty:
        fig5.add_trace(_filtered_trace(df_a_c, "fwd_pct", compare_date, COLOR_COMP,
                                       width=1.5, dash=DASH_COMP, size=5))
    fig5.update_layout(**_layout(
        "⑤ Annual Fwd (January contracts)", "Contract", "Forward Rate (% a.a.)", height=380,
    ))
    st.plotly_chart(fig5, width="stretch")
