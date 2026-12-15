"""
IBC-Br — BCB economic activity index
"""

import os
import sys

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from data_pipeline import ibcbr

st.set_page_config(page_title="IBC-Br", layout="wide")

PT = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"]
CRIMSON, GRAY, NAVY = "#C8003C", "#A0A0A0", "#1B2A4A"
SECTOR_COLORS = {"agro": "#5B2A4E", "total": CRIMSON, "impostos": "#F5A623",
                 "industria": NAVY, "servicos": "#12A08A"}


def _m(d: pd.Timestamp) -> str:
    return f"{PT[d.month - 1]}/{d:%y}"


@st.cache_data(ttl=3600)
def _load() -> pd.DataFrame:
    return ibcbr.load_ibcbr()


w = _load()
if w.empty:
    st.title("IBC-Br")
    st.info("No IBC-Br data yet. Go to **Update Data → ⑥ IBC-Br** and click the download button.")
    st.stop()

last = w["total_sa"].dropna().index.max()

st.sidebar.header("IBC-Br")
start_year = st.sidebar.slider("Charts start in", 2003, last.year - 1, 2011)
start = pd.Timestamp(start_year, 1, 1)
st.sidebar.caption("Source: BCB (SGS). Index 2002 = 100; SA = BCB's seasonally adjusted series.")


def layout(fig: go.Figure, title: str, height: int = 460, pct: bool = False):
    ticks = [d for d in fig.data[0].x if pd.Timestamp(d).month == 10] if fig.data else []
    fig.update_layout(
        title=dict(text=title, font=dict(color=CRIMSON, size=16)),
        template="plotly_white", paper_bgcolor="white", plot_bgcolor="white", font=dict(color="#222"),
        height=height, margin=dict(t=50, b=40, l=10, r=10), hovermode="x unified",
        xaxis=dict(tickvals=ticks, ticktext=[_m(pd.Timestamp(d)) for d in ticks], tickangle=-35,
                   showline=True, linecolor="#555", mirror=True),
        yaxis=dict(ticksuffix="%" if pct else "", showline=True, linecolor="#555", mirror=True),
        legend=dict(orientation="h", yanchor="top", y=-0.15, xanchor="center", x=0.5),
    )


def header(key: str, title: str):
    s = w[f"{key}_sa"].dropna()
    st.subheader(title)
    st.caption(
        f"{ibcbr.mom(s).iloc[-1]:+.2f}% MoM SA — Carrego para o ano: {ibcbr.carry_year(s):+.2f}% — "
        f"Carrego no trimestre: {ibcbr.carry_quarter(s):+.2f}%"
    )


def level_chart(key: str, title: str, name: str, chart_key: str):
    s = w[f"{key}_sa"].dropna()
    m3 = ibcbr.mm3m(s)
    s, m3 = s[s.index >= start], m3[m3.index >= start]
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=s.index, y=s, name=f"{name}: {s.iloc[-1]:.2f}", line=dict(color=CRIMSON, width=2.5)))
    fig.add_trace(go.Scatter(x=m3.index, y=m3, name=f"MM3M: {m3.iloc[-1]:.2f}",
                             line=dict(color=GRAY, width=2.5, dash="dash")))
    layout(fig, title)
    st.plotly_chart(fig, width="stretch", key=chart_key)


# ---------------------------------------------------------------------------
# Header + table
# ---------------------------------------------------------------------------
st.title("IBC-Br")
st.caption(f"Latest month: **{_m(last)}**")

cols = list(w.index[w.index <= last][-4:])
rows = []
for s in ibcbr.SECTORS:
    sa = w[f"{s.key}_sa"]
    label = f"{s.label} SA"
    rows.append({"MoM": label, "Pesos aproximados": s.weight,
                 **{f"01/{_m(c)}": ibcbr.mom(sa).get(c) for c in cols}})
order = ["total", "agro", "industria", "servicos", "impostos", "ex_agro"]
tbl = pd.DataFrame(rows).set_index(pd.Index([s.key for s in ibcbr.SECTORS])).loc[order].reset_index(drop=True)
strong = {0, len(tbl) - 1}


def _style(df):
    out = pd.DataFrame("", index=df.index, columns=df.columns)
    for i in df.index:
        bg = "#E98BA6" if i in strong else "#F6DDE5"
        out.loc[i, :] = f"background-color: {bg}; color: #111;" + (" font-weight: bold;" if i in strong else "")
    return out


st.subheader("Variação mensal e pesos aproximados por abertura")
st.dataframe(
    tbl.style.apply(_style, axis=None).format(
        {"Pesos aproximados": "{:.1f}%", **{c: "{:+.2f}%" for c in tbl.columns[2:]}}, na_rep="–"),
    hide_index=True, width="stretch",
)
st.caption("Pesos aproximados are analytical parameters from the reference report — not official BCB weights.")

# ---------------------------------------------------------------------------
# Charts
# ---------------------------------------------------------------------------
st.divider()
header("total", "IBC-Br")
level_chart("total", "Índice SA e MM3M", "IBC-Br SA", "lvl-total")

st.divider()
header("ex_agro", "IBC-Br — Ex-Agropecuária")
level_chart("ex_agro", "Índice Ex-Agro SA e MM3M", "IBC-Br Ex-Agro SA", "lvl-exagro")

st.divider()
st.subheader("IBC-Br — YoY")
basis = st.radio("YoY computed on", ["SA index (as in the report)", "NSA index"], horizontal=True)
idx = w["total_sa"] if basis.startswith("SA") else w["total"]
y, y3 = ibcbr.yoy(idx), ibcbr.yoy(ibcbr.mm3m(idx))
y, y3 = y[y.index >= start].dropna(), y3[y3.index >= start].dropna()
fig = go.Figure()
fig.add_trace(go.Scatter(x=y.index, y=y, name=f"IBC-Br YoY: {y.iloc[-1]:.1f}%", line=dict(color=CRIMSON, width=2.5)))
fig.add_trace(go.Scatter(x=y3.index, y=y3, name=f"MM3M YoY: {y3.iloc[-1]:.1f}%",
                         line=dict(color=NAVY, width=2.5, dash="dash")))
fig.add_hline(y=0, line_color="#222", line_width=1)
layout(fig, "YoY e MM3M YoY", pct=True)
st.plotly_chart(fig, width="stretch", key="yoy")

st.divider()
st.subheader("IBC-Br — Total x Aberturas SA")
base = start
fig = go.Figure()
for key in ("agro", "total", "impostos", "industria", "servicos"):
    s = ibcbr.rebase(w[f"{key}_sa"], base.strftime("%Y-%m-%d"))
    s = s[s.index >= base].dropna()
    name = "IBC-Br Total" if key == "total" else ibcbr.BY_KEY[key].label
    fig.add_trace(go.Scatter(x=s.index, y=s, name=f"{name}: {s.iloc[-1]:.1f}",
                             line=dict(color=SECTOR_COLORS[key], width=2.5)))
layout(fig, f"Base = 100 em {_m(base)}")
st.plotly_chart(fig, width="stretch", key="sectors")
