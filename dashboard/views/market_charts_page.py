"""
Market Charts — performance, rankings, spreads & ratios, correlations
"""

import os
import sys
from datetime import date, timedelta

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from dashboard.market_table import refresh_catalog
from data_pipeline import markets
from data_pipeline import market_charts as mc
from data_pipeline import portfolio as pf
from data_pipeline.market_monitor import PERIODS, change_kind, monitor_table
from data_pipeline.stocks import STOCK_PREFIX

st.set_page_config(page_title="Market Charts", layout="wide")

TEMPLATE = "plotly_white"
UP, DOWN = "#1a9850", "#d73027"
CLASS_ORDER = ["Equity", "Stocks", "FX", "Rates", "Credit", "Commodity", "Others"]
RANGES = {"1M": 31, "3M": 92, "6M": 183, "YTD": None, "1Y": 366, "3Y": 3 * 366, "5Y": 5 * 366,
          "10Y": 10 * 366, "Max": None}
DEFAULT_CORR = ["EQ_US_SPX", "EQ_US_NDX", "EQ_BR_IBOV", "EQ_EM_EEM", "FX_US_DXY", "FX_BR_USDBRL",
                "FX_JP_USDJPY", "RT_US_2Y", "RT_US_10Y", "CR_US_HY", "CM_GOLD", "CM_BRENT", "CM_COPPER",
                "OT_BTC", "OT_US_VIX"]

refresh_catalog()
ALL_IDS = [a.asset_id for a in sorted(markets.ASSETS, key=lambda a: (CLASS_ORDER.index(a.display_class), a.subclass))]


def _fmt_option(aid: str) -> str:
    a = markets.BY_ID[aid]
    return f"{mc.label(aid)}  ·  {a.display_class}"


@st.cache_data(ttl=3600, show_spinner="Loading prices…")
def _load(ids: tuple, start: date) -> pd.DataFrame:
    return markets.load_prices(list(ids), start=start)


@st.cache_data(ttl=3600)
def _latest() -> date | None:
    rows = markets.get_client().table("market_prices_latest").select("last_date").execute().data
    return max((date.fromisoformat(r["last_date"]) for r in rows), default=None)


def _start(rng: str, end: date) -> date:
    if rng == "Max":
        return markets.HISTORY_START
    if rng == "YTD":
        return date(end.year - 1, 12, 31)
    return end - timedelta(days=RANGES[rng])


def _layout(fig: go.Figure, title: str, height: int = 480, **kw):
    fig.update_layout(title=title, template=TEMPLATE, height=height, hovermode="x unified",
                      margin=dict(t=60, b=40, l=10, r=10),
                      legend=dict(orientation="h", yanchor="top", y=-0.12, xanchor="left", x=0), **kw)


latest = _latest()
if latest is None:
    st.title("Market Charts")
    st.info("No market prices yet. Go to **Update Data → ⑦ Market prices** and download them.")
    st.stop()

st.title("Market Charts")
st.caption(f"Data up to **{latest:%d/%m/%Y}** · FX shown as USD vs currency (+ = stronger USD) · "
           "ETF performance includes dividends · holidays carried forward up to 5 weekdays.")

tab_perf, tab_rank, tab_spread, tab_corr, tab_pf = st.tabs(
    ["Performance", "Rankings", "Spreads & ratios", "Correlations", "Portfolio"])

# ---------------------------------------------------------------------------
# Performance
# ---------------------------------------------------------------------------
with tab_perf:
    c1, c2, c3 = st.columns([4, 2, 2])
    ids = c1.multiselect("Assets", ALL_IDS, default=["EQ_US_SPX", "EQ_BR_IBOV", "EQ_EM_EEM", "CM_GOLD"],
                         format_func=_fmt_option, key="perf_ids")
    rng = c2.segmented_control("Period", list(RANGES), default="1Y", key="perf_rng") or "1Y"
    mode = c3.radio("Show", ["Performance", "Levels"], horizontal=True, key="perf_mode",
                    help="Performance: prices rebased to 100, rates/spreads/vol as change from start (bps/pts). "
                         "Levels: actual values (two assets → one axis each).")
    log = st.checkbox("Log scale", key="perf_log")
    if ids:
        long = _load(tuple(ids), _start(rng, latest))
        level, tr = mc.wide(long), mc.wide(long, "adj_close")
        fig = go.Figure()
        if mode == "Performance":
            reb, chg = mc.performance(level, tr)
            for aid in reb:
                fig.add_trace(go.Scatter(x=reb.index, y=reb[aid], name=f"{mc.label(aid)} ({reb[aid].dropna().iloc[-1] - 100:+.1f}%)"))
            for aid in chg:
                unit = "bps" if change_kind(markets.BY_ID[aid]) == "bps" else "pts"
                fig.add_trace(go.Scatter(x=chg.index, y=chg[aid], yaxis="y2" if not reb.empty else "y",
                                         line=dict(dash="dot"),
                                         name=f"{mc.label(aid)} ({chg[aid].dropna().iloc[-1]:+.0f} {unit}, rhs)"
                                         if not reb.empty else f"{mc.label(aid)} ({chg[aid].dropna().iloc[-1]:+.0f} {unit})"))
            extra = dict(yaxis=dict(title="Rebased = 100" if not reb.empty else "Change", type="log" if log else "linear"))
            if not reb.empty and not chg.empty:
                extra["yaxis2"] = dict(title="Change (bps / pts)", overlaying="y", side="right", showgrid=False)
            _layout(fig, f"Performance — {rng}", **extra)
        else:
            two = len(ids) == 2
            for i, aid in enumerate(ids):
                s = level[aid].dropna() if aid in level else pd.Series(dtype=float)
                fig.add_trace(go.Scatter(x=s.index, y=s, name=mc.label(aid) + (" (rhs)" if two and i == 1 else ""),
                                         yaxis="y2" if two and i == 1 else "y"))
            extra = dict(yaxis=dict(type="log" if log else "linear"))
            if two:
                extra["yaxis2"] = dict(overlaying="y", side="right", showgrid=False, type="log" if log else "linear")
            _layout(fig, f"Levels — {rng}", **extra)
        st.plotly_chart(fig, width="stretch")

# ---------------------------------------------------------------------------
# Rankings
# ---------------------------------------------------------------------------
@st.cache_data(ttl=3600, show_spinner="Computing changes…")
def _monitor(end: date) -> pd.DataFrame:
    return monitor_table(markets.load_prices(start=end - timedelta(days=420)), pd.Timestamp(end))


with tab_rank:
    mon = _monitor(latest)
    c1, c2, c3, c4 = st.columns([2, 3, 2, 2])
    by = c1.radio("Group by", ["Class", "Subclass", "Region"], horizontal=True, key="rk_by")
    groups = sorted(mon[by].dropna().unique(), key=lambda g: (CLASS_ORDER.index(g) if g in CLASS_ORDER else 99, g))
    grp = c2.selectbox(by, groups, key="rk_grp")
    period = c3.selectbox("Period", list(PERIODS), index=list(PERIODS).index("1M"), key="rk_period")
    metric = c4.radio("Rank by", ["Change", "z-score"], horizontal=True, key="rk_metric",
                      help="z-scores have no units, so they also rank mixed groups (e.g. % and bps) fairly.")
    sub = mon[mon[by] == grp]
    col = period if metric == "Change" else f"z {period}"
    kinds = [None] if metric == "z-score" else sorted(sub["kind"].unique())
    for kind in kinds:
        part = sub if kind is None else sub[sub["kind"] == kind]
        part = part.dropna(subset=[col]).sort_values(col)
        if part.empty:
            continue
        unit = {"pct": "%", "bps": " bps", "pts": " pts", None: "σ"}[kind]
        fig = go.Figure(go.Bar(
            x=part[col], y=part["Asset"], orientation="h",
            marker_color=[UP if v > 0 else DOWN for v in part[col]],
            text=[f"{v:+.2f}{unit}" if kind in ("pct", "pts") else f"{v:+.{0 if kind == 'bps' else 1}f}{unit}"
                  for v in part[col]],
            textposition="outside", cliponaxis=False,
            hovertemplate="<b>%{y}</b><br>%{x:+.2f}" + unit + "<extra></extra>",
        ))
        title = f"{grp} — {period} {'change' if metric == 'Change' else 'z-score'}"
        if kind and len(kinds) > 1:
            title += f" ({unit.strip()})"
        _layout(fig, title, height=max(260, 24 * len(part) + 90))
        fig.update_layout(hovermode="closest", yaxis=dict(automargin=True))
        st.plotly_chart(fig, width="stretch", key=f"rank-{kind}")
    st.caption("FX: + = stronger USD. Changes are measured from each asset's own last close.")

# ---------------------------------------------------------------------------
# Spreads & ratios
# ---------------------------------------------------------------------------
if "custom_derived" not in st.session_state:
    st.session_state.custom_derived = []          # [{"name", "a", "b", "op"}]
if "sp_picks" not in st.session_state:
    st.session_state.sp_picks = ["US 10Y − 2Y (bps)", "Copper / Gold", "Ibovespa in USD (IBOV / USDBRL)"]


def _add_custom():
    a, b, op = st.session_state.new_a, st.session_state.new_b, st.session_state.new_op
    if a == b:
        st.session_state.custom_msg = "Pick two different assets."
        return
    name = f"{mc.label(a)} {'/' if op == 'ratio' else '−'} {mc.label(b)}"
    if any(c["name"] == name for c in st.session_state.custom_derived):
        st.session_state.custom_msg = f"“{name}” already exists."
        return
    st.session_state.custom_derived.append({"name": name, "a": a, "b": b, "op": op})
    st.session_state.sp_picks = [*st.session_state.sp_picks, name]
    st.session_state.custom_msg = f"Added “{name}”."


def _remove_custom(name: str):
    st.session_state.custom_derived = [c for c in st.session_state.custom_derived if c["name"] != name]
    st.session_state.sp_picks = [p for p in st.session_state.sp_picks if p != name]


with tab_spread:
    customs = {c["name"]: mc.Derived(c["name"], c["a"], c["b"], c["op"]) for c in st.session_state.custom_derived}
    c1, c2 = st.columns([5, 2])
    picks = c1.multiselect("Spreads & ratios to show", [d.name for d in mc.DERIVED] + list(customs),
                           key="sp_picks")
    rng_s = c2.segmented_control("Period", list(RANGES), default="3Y", key="sp_rng") or "3Y"
    with st.expander("➕ Create your own ratio or spread from any asset", expanded=not customs):
        with st.form("new_ratio"):
            x1, x2, x3 = st.columns([3, 3, 2])
            x1.selectbox("A", ALL_IDS, format_func=_fmt_option, index=ALL_IDS.index("EQ_US_NDX"), key="new_a")
            x2.selectbox("B", ALL_IDS, format_func=_fmt_option, index=ALL_IDS.index("EQ_US_SPX"), key="new_b")
            x3.radio("Operation", ["ratio", "spread"], horizontal=True, key="new_op",
                     format_func=lambda o: "A / B" if o == "ratio" else "A − B")
            st.form_submit_button("Add", type="primary", on_click=_add_custom)
        if msg := st.session_state.pop("custom_msg", None):
            st.caption(msg)
        for name in customs:
            r1, r2 = st.columns([6, 1])
            r1.markdown(f"• {name}")
            r2.button("Remove", key=f"rm-{name}", on_click=_remove_custom, args=(name,))
        st.caption("Custom series stay while the app is open (they are not saved to the database).")

    by_name = {**{d.name: d for d in mc.DERIVED}, **customs}
    series = [by_name[p] for p in picks if p in by_name]
    need = sorted({x for d in series for x in (d.a, d.b)})
    if series:
        quotes = mc.wide(_load(tuple(need), _start(rng_s, latest)), "adj_close", display=False)
        cols = st.columns(2)
        for i, d in enumerate(series):
            if d.a not in quotes or d.b not in quotes:
                cols[i % 2].info(f"{d.name}: no data in this period.")
                continue
            s = mc.derived_series(quotes, d.a, d.b, d.op)
            if s.empty:
                cols[i % 2].info(f"{d.name}: no overlapping data in this period.")
                continue
            fig = go.Figure(go.Scatter(x=s.index, y=s, line=dict(width=2, color="#2c7fb8"), name=d.name))
            last = s.iloc[-1]
            last_txt = f"{last:,.0f}" if abs(last) >= 1000 else (f"{last:,.2f}" if abs(last) >= 1 else f"{last:.4g}")
            fig.add_hline(y=last, line_dash="dot", line_color="#999",
                          annotation_text=f"last {last_txt}", annotation_position="top left")
            _layout(fig, d.name, height=340)
            fig.update_layout(showlegend=False)
            cols[i % 2].plotly_chart(fig, width="stretch", key=f"sp-{i}")
    st.caption("Ratios and spreads use market quotes (e.g. USDBRL as BRL per USD), with ETFs "
               "dividend-adjusted so factor ratios are total-return. "
               "Brazil DI series exist only from the first date in your DI table.")

# ---------------------------------------------------------------------------
# Correlations
# ---------------------------------------------------------------------------
GROUPS: dict[str, list[str]] = {}
for _a in markets.ASSETS:
    GROUPS.setdefault(f"{_a.display_class} › {_a.subclass.removeprefix(STOCK_PREFIX)}", []).append(_a.asset_id)
if "co_ids" not in st.session_state:
    st.session_state.co_ids = list(DEFAULT_CORR)


def _co_add_group():
    add = [a for a in GROUPS[st.session_state.co_group] if a not in st.session_state.co_ids]
    st.session_state.co_ids = [*st.session_state.co_ids, *add]


def _co_set(ids: list[str]):
    st.session_state.co_ids = list(ids)


with tab_corr:
    c1, c2 = st.columns([5, 2])
    cids = c1.multiselect("Assets (add or remove any)", ALL_IDS, format_func=_fmt_option, key="co_ids")
    window = c2.segmented_control("Window", ["1M", "3M", "6M", "1Y"], default="3M", key="co_win") or "3M"
    g1, g2, g3, g4 = st.columns([3, 1, 1, 1])
    g1.selectbox("Add a whole group", list(GROUPS), key="co_group",
                 format_func=lambda g: f"{g}  ({len(GROUPS[g])})", label_visibility="collapsed")
    g2.button("Add group", on_click=_co_add_group, width="stretch")
    g3.button("Default set", on_click=_co_set, args=(DEFAULT_CORR,), width="stretch")
    g4.button("Clear", on_click=_co_set, args=([],), width="stretch")
    days = {"1M": 31, "3M": 92, "6M": 183, "1Y": 366}[window]
    if len(cids) >= 2:
        raw = mc.wide(_load(tuple(cids), latest - timedelta(days=days + 400)), fill=False)
        chg = mc.daily_changes(raw)
        recent = chg.loc[pd.Timestamp(latest - timedelta(days=days)):]
        corr = recent.corr(min_periods=10)
        order_ids = [a for a in cids if a in corr.columns]
        corr = corr.loc[order_ids, order_ids]
        names = [mc.label(a) for a in corr.columns]
        fig = go.Figure(go.Heatmap(
            z=corr.values, x=names, y=names, zmin=-1, zmax=1, colorscale="RdBu", reversescale=False,
            text=np.round(corr.values, 2), texttemplate="%{text:.2f}", textfont=dict(size=10),
            hovertemplate="%{y} vs %{x}: %{z:.2f}<extra></extra>",
        ))
        _layout(fig, f"Correlation of daily changes — last {window}", height=max(420, 32 * len(cids) + 160))
        fig.update_layout(yaxis=dict(autorange="reversed"), hovermode="closest")
        st.plotly_chart(fig, width="stretch")
        st.caption("Daily changes: log returns for prices, bps/pts for rates, spreads and vol; FX as USD vs "
                   "currency. Holidays are left out (not carried forward). Asian and US closes differ in time, "
                   "which lowers same-day correlations between them.")

        st.markdown("##### Rolling correlation")
        r1, r2, r3 = st.columns([3, 3, 2])
        pa = r1.selectbox("A", cids, format_func=mc.label, index=0, key="ro_a")
        pb = r2.selectbox("B", cids, format_func=mc.label, index=min(1, len(cids) - 1), key="ro_b")
        rwin = r3.segmented_control("Rolling window", ["1M", "3M", "6M"], default="3M", key="ro_win") or "3M"
        if pa != pb:
            hist = mc.wide(_load((pa, pb), latest - timedelta(days=5 * 366)), fill=False)
            hc = mc.daily_changes(hist).dropna()
            n = {"1M": 21, "3M": 63, "6M": 126}[rwin]
            rc = hc[pa].rolling(n, min_periods=int(n * 0.8)).corr(hc[pb]).dropna()
            fig = go.Figure(go.Scatter(x=rc.index, y=rc, line=dict(color="#2c7fb8", width=2), name="corr"))
            fig.add_hline(y=0, line_color="#666", line_width=1)
            _layout(fig, f"{mc.label(pa)} vs {mc.label(pb)} — rolling {rwin} correlation (5 years)", height=340)
            fig.update_layout(showlegend=False, yaxis=dict(range=[-1, 1]))
            st.plotly_chart(fig, width="stretch")
    else:
        st.info("Pick at least two assets.")

# ---------------------------------------------------------------------------
# Portfolio
# ---------------------------------------------------------------------------
PF_IDS = [a for a in ALL_IDS if change_kind(markets.BY_ID[a]) == "pct"]   # investable (price) assets
PF_LABEL = {a: _fmt_option(a) for a in PF_IDS}
PF_ID = {v: k for k, v in PF_LABEL.items()}
PRESETS = {
    "Classic 60/40 (S&P 500 / 7-10Y Treasuries)": {"EQ_US_SPX": 60, "RT_US_IEF": 40},
    "Equity 60 / IG credit 40": {"EQ_US_SPX": 60, "CR_US_LQD": 40},
    "Momentum vs market (long MTUM, short S&P 500)": {"EQ_ST_MTUM": 100, "EQ_US_SPX": -100},
    "Value vs growth (long IWD, short IWF)": {"EQ_ST_IWD": 100, "EQ_ST_IWF": -100},
    "Global macro mix": {"EQ_US_SPX": 30, "EQ_EM_EEM": 15, "RT_US_IEF": 25, "CM_GOLD": 15, "EQ_ST_DBMF": 15},
    "Curve steepener: long SHY, short TLT (≈ duration-neutral)": {"RT_US_SHY": 100, "RT_US_TLT": -12},
    "Brazil: long Ibovespa, short BRL (long USDBRL)": {"EQ_BR_IBOV": 100, "FX_BR_USDBRL": 50},
}


def _pf_frame(w: dict) -> pd.DataFrame:
    return pd.DataFrame({"Asset": [PF_LABEL[a] for a in w], "Weight %": [float(v) for v in w.values()]})


if "pf_rows" not in st.session_state:
    st.session_state.pf_rows = _pf_frame(PRESETS["Classic 60/40 (S&P 500 / 7-10Y Treasuries)"])
    st.session_state.pf_ver = 0


def _load_preset():
    st.session_state.pf_rows = _pf_frame(PRESETS[st.session_state.pf_preset])
    st.session_state.pf_ver += 1          # new editor key → shows the preset


def _corr_bg(v) -> str:
    """Blue for positive, red for negative correlation; stronger colour = larger |corr|."""
    if pd.isna(v):
        return ""
    t = min(abs(v), 1)
    base = (44, 127, 184) if v > 0 else (215, 48, 39)
    rgb = tuple(round(255 + (c - 255) * t * 0.85) for c in base)
    return f"background-color: rgb{rgb}; color: {'#fff' if t > 0.6 else '#1a1a1a'}"


with tab_pf:
    st.caption("Build a portfolio from any price asset: **+ = long, − = short**, weights in % of NAV. "
               "Whatever is not invested (incl. short proceeds) is cash at 0%, so Sharpe uses rf = 0. "
               "ETFs are total return; FX is spot only (no carry), direction USD vs currency "
               "(long USDBRL = long USD / short BRL). Yields, credit spreads and vol indices are levels, "
               "not investable, so they are not offered.")
    p1, p2 = st.columns([4, 1])
    p1.selectbox("Start from an example", list(PRESETS), key="pf_preset")
    p2.button("Load example", on_click=_load_preset, width="stretch")

    e1, e2 = st.columns([3, 2])
    with e1:
        edited = st.data_editor(
            st.session_state.pf_rows, num_rows="dynamic", hide_index=True, width="stretch",
            key=f"pf_editor_{st.session_state.pf_ver}",
            column_config={
                "Asset": st.column_config.SelectboxColumn("Asset", options=list(PF_ID), required=True, width="large"),
                "Weight %": st.column_config.NumberColumn("Weight %", format="%+.1f", step=5.0, required=True,
                                                          help="+ long, − short, in % of NAV"),
            },
        )
    with e2:
        rng_p = st.segmented_control("Period", list(RANGES), default="5Y", key="pf_rng") or "5Y"
        reb = st.radio("Rebalancing", ["monthly", "daily", "none"], horizontal=True, key="pf_reb",
                       format_func={"monthly": "Monthly", "daily": "Daily", "none": "Buy & hold"}.get,
                       help="Monthly: back to target weights on the first business day of each month. "
                            "Buy & hold: weights drift from the start.")
        bench_lbl = st.selectbox("Benchmark", ["None", *PF_ID], index=1 + list(PF_ID).index(PF_LABEL["EQ_US_SPX"]),
                                 key="pf_bench")

    rows = edited.dropna(subset=["Asset", "Weight %"])
    rows = rows[rows["Weight %"] != 0]
    weights: dict[str, float] = {}
    for r in rows.itertuples():
        weights[PF_ID[r.Asset]] = weights.get(PF_ID[r.Asset], 0) + r[2] / 100
    bench = None if bench_lbl == "None" else PF_ID[bench_lbl]

    if not weights:
        st.info("Add at least one asset with a non-zero weight.")
    else:
        gross, net = sum(abs(v) for v in weights.values()), sum(weights.values())
        with e2:
            st.caption(f"Gross exposure **{gross:.0%}** · net **{net:+.0%}** · cash **{1 - net:+.0%}**")
        factor_ids = {aid for aid, _ in pf.FACTORS.values()}
        need = tuple(sorted(set(weights) | ({bench} if bench else set()) | factor_ids))
        prices = mc.wide(_load(need, _start(rng_p, latest)), "adj_close")
        missing = [a for a in weights if a not in prices or prices[a].dropna().empty]
        if missing:
            st.warning("No prices in this period for: " + ", ".join(mc.label(a) for a in missing))
        else:
            firsts = {a: prices[a].first_valid_index() for a in weights}
            start_eff = max(firsts.values())
            if start_eff > prices.index[0] + pd.Timedelta(days=7):
                late = max(firsts, key=firsts.get)
                st.info(f"Backtest starts on **{start_eff:%d/%m/%Y}**, the first date with prices for every asset "
                        f"(limited by {mc.label(late)}).")
            res = pf.backtest(prices.loc[start_eff:], weights, reb)
            bret = None
            if bench:
                bp = prices[bench].loc[res.index[0]:].ffill()
                bret = bp.pct_change()
            m = pf.metrics(res, bret)

            # NAV chart
            fig = go.Figure(go.Scatter(x=res.index, y=res["nav"], name="Portfolio", line=dict(color="#2c7fb8", width=2.5)))
            if bench:
                bnav = bp / bp.iloc[0] * 100
                fig.add_trace(go.Scatter(x=bnav.index, y=bnav, name=mc.label(bench),
                                         line=dict(color="#999", width=1.5, dash="dot")))
            _layout(fig, f"Portfolio NAV (start = 100) — {m['Total return'] * 100:+.1f}% total, "
                         f"{m['Annualized return (CAGR)'] * 100:+.1f}% a year", height=440)
            st.plotly_chart(fig, width="stretch", key="pf_nav")

            # Key numbers
            k = st.columns(6)
            for col, (lab, key) in zip(k, [("CAGR", "Annualized return (CAGR)"), ("Volatility", "Annualized volatility"),
                                            ("Sharpe", "Sharpe (rf = 0)"), ("Max drawdown", "Max drawdown"),
                                            ("Max DD 12M", "Max drawdown, last 12M"),
                                            ("Longest under water", "Longest time under water (days)")]):
                val = pf.fmt_metric(key, m[key]) + (" days" if "days" in key else "")
                col.metric(lab, val)

            d1, d2 = st.columns([3, 2])
            with d1:
                dd = pf.drawdown(res["nav"]) * 100
                fig = go.Figure(go.Scatter(x=dd.index, y=dd, fill="tozeroy", line=dict(color="#d73027", width=1),
                                           name="Drawdown"))
                if bench:
                    bdd = pf.drawdown(bnav) * 100
                    fig.add_trace(go.Scatter(x=bdd.index, y=bdd, line=dict(color="#999", width=1, dash="dot"),
                                             name=mc.label(bench)))
                _layout(fig, "Drawdown from previous high (%) — the time under water", height=320)
                st.plotly_chart(fig, width="stretch", key="pf_dd")

                contrib = res.filter(like="contrib_").sum().rename(lambda c: mc.label(c[8:])).sort_values()
                fig = go.Figure(go.Bar(x=contrib.values, y=contrib.index, orientation="h",
                                       marker_color=[UP if v > 0 else DOWN for v in contrib],
                                       text=[f"{v:+.1f} pp" for v in contrib], textposition="outside",
                                       cliponaxis=False))
                _layout(fig, "Contribution by asset (sum of daily P&L, % points)",
                        height=max(220, 40 * len(contrib) + 100))
                fig.update_layout(hovermode="closest", showlegend=False, margin=dict(t=60, b=40, l=10, r=70))
                st.plotly_chart(fig, width="stretch", key="pf_contrib")
            with d2:
                st.markdown("##### Statistics")
                st.dataframe(
                    pd.DataFrame({"Metric": list(m), "Value": [pf.fmt_metric(a, b) for a, b in m.items()]}),
                    hide_index=True, width="stretch", height=38 + 35 * len(m),
                )

            st.markdown("##### Beta and correlation vs macro factors")
            fx = pf.factor_exposures(res["ret"], prices.loc[res.index[0]:])
            num = ["Beta", "Correlation", "Beta 12M", "Correlation 12M"]
            st.dataframe(
                fx.style.format("{:+.2f}", subset=num, na_rep="–")
                  .map(_corr_bg, subset=["Correlation", "Correlation 12M"]),
                hide_index=True, width="stretch",
            )
            st.caption("Daily returns over the backtest period and the last 12 months. Beta = portfolio move (%) "
                       "per 1% move in the factor; for VIX, per 1-point rise. Oil = Brent; DXY = dollar index "
                       "(+ = stronger USD). Days a factor did not trade are left out.")

            st.markdown("##### Monthly returns (%)")
            mt = pf.monthly_table(res["nav"])
            st.dataframe(
                mt.style.format("{:+.1f}", na_rep="").map(
                    lambda v: "" if pd.isna(v) else f"color: {UP if v > 0 else DOWN}"),
                width="stretch",
            )
