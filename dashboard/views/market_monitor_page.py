"""
Market Monitor — daily cross-asset snapshot
"""

import os
import sys
from datetime import date, timedelta

import pandas as pd
import streamlit as st

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from data_pipeline import markets
from data_pipeline.market_monitor import PERIODS, monitor_table

st.set_page_config(page_title="Market Monitor", layout="wide")

CLASS_ORDER = ["Equity", "FX", "Rates", "Credit", "Commodity", "Others"]
CHANGE_COLS = list(PERIODS)
Z_COLS = [f"z {p}" for p in PERIODS]
UP, DOWN = "#1a9850", "#d73027"


@st.cache_data(ttl=3600, show_spinner="Loading prices…")
def _load(start: date) -> pd.DataFrame:
    return markets.load_prices(start=start)


@st.cache_data(ttl=3600)
def _latest_date() -> date | None:
    rows = markets.get_client().table("market_prices_latest").select("last_date").execute().data
    return max((date.fromisoformat(r["last_date"]) for r in rows), default=None)


latest = _latest_date()
if latest is None:
    st.title("Market Monitor")
    st.info("No market prices yet. Go to **Update Data → ⑦ Market prices** and download them.")
    st.stop()

# ---------------------------------------------------------------------------
# Sidebar
# ---------------------------------------------------------------------------
st.sidebar.header("Market Monitor")
asof = st.sidebar.date_input("As of", value=latest, max_value=latest)
classes = st.sidebar.multiselect("Class", CLASS_ORDER, default=CLASS_ORDER)
regions = sorted({a.region for a in markets.ASSETS})
region_sel = st.sidebar.multiselect("Region", regions, default=regions)
search = st.sidebar.text_input("Search", placeholder="e.g. BRL, gold, XL")

long = _load(asof - timedelta(days=420))
table = monitor_table(long, pd.Timestamp(asof))
if table.empty:
    st.warning("No prices for this date range.")
    st.stop()

table = table[table["Class"].isin(classes) & table["Region"].isin(region_sel)]
if search:
    table = table[table["Asset"].str.contains(search, case=False) | table["asset_id"].str.contains(search, case=False)]

# ---------------------------------------------------------------------------
# Header
# ---------------------------------------------------------------------------
st.title("Market Monitor")
st.caption(
    f"As of **{asof:%d/%m/%Y}** · Changes in **%** for prices, **bps** for rates and credit spreads, "
    "**pts** for VIX/VVIX/MOVE · ETF returns include dividends · "
    "**FX shown as USD vs currency (+ = stronger USD)**; crosses without USD as quoted · "
    "Each asset is measured from its own last close (a holiday shows its last real move) · "
    "z = the move in standard deviations implied by the last year's daily volatility over that period "
    "(|z| ≥ 2 highlighted); tables are sorted by z 1D — click a header to re-sort · "
    "gray = price older than its source normally lags (FRED publishes 1–2 days late)."
)


def _fmt_level(v: float) -> str:
    if pd.isna(v):
        return " "
    if abs(v) >= 1000:
        return f"{v:,.0f}"
    if abs(v) >= 10:
        return f"{v:,.2f}"
    return f"{v:.4f}"


def _style(df: pd.DataFrame, kinds: pd.Series, stale: pd.Series):
    sty = df.style
    for kind, fmt in (("pct", "{:+.2f}%"), ("bps", "{:+.0f}"), ("pts", "{:+.2f}")):
        rows = kinds.index[kinds == kind]
        if len(rows):
            sty = sty.format(fmt, subset=pd.IndexSlice[rows, CHANGE_COLS], na_rep="–")
    sty = sty.format(_fmt_level, subset=["Last"])
    sty = sty.format("{:+.1f}", subset=Z_COLS, na_rep="–")

    def colour(v):
        if pd.isna(v) or v == 0:
            return ""
        return f"color: {UP if v > 0 else DOWN}"

    def zcolour(v):
        if pd.isna(v) or abs(v) < 2:
            return ""
        return f"background-color: {'rgba(26,152,80,0.18)' if v > 0 else 'rgba(215,48,39,0.18)'}; font-weight: 600"

    sty = sty.map(colour, subset=CHANGE_COLS).map(zcolour, subset=Z_COLS)
    sty = sty.apply(lambda r: ["color: #9e9e9e" if stale[r.name] else "" for _ in r], axis=1)
    return sty


COLUMN_CONFIG = {
    "Asset": st.column_config.TextColumn(width="medium"),
    **{z: st.column_config.NumberColumn(width="small") for z in Z_COLS},
    "52w range": st.column_config.ProgressColumn(
        "52w range", min_value=0, max_value=100, format="%.0f%%", color="#5b8def",
        help="Where the latest price sits between the 1-year low (0%) and high (100%)."),
    "Trend 3M": st.column_config.LineChartColumn("Trend 3M", width="small", color="auto"),
    "Market quote": st.column_config.TextColumn(
        help="Market convention for pairs shown inverted (e.g. EURUSD for the USDEUR row)."),
    "Last date": st.column_config.TextColumn(help="Date of the last real price, shown when it is stale."),
}

order = {a.asset_id: i for i, a in enumerate(markets.ASSETS)}
for cls in [c for c in CLASS_ORDER if c in set(table["Class"])]:
    sub = table[table["Class"] == cls].copy()
    sub["_o"] = sub["asset_id"].map(order)
    # Default order: biggest positive 1D surprise first (click any header to re-sort)
    sub = sub.sort_values(["z 1D", "_o"], ascending=[False, True], na_position="last").reset_index(drop=True)
    stale = sub["stale"].astype(bool)
    view = sub[["Asset", "Subclass", "Country", "Last", "Market quote", *CHANGE_COLS, *Z_COLS,
                "52w range", "Trend 3M", "Last date"]].copy()
    view["Last date"] = [str(d) if s_ else " " for d, s_ in zip(view["Last date"], stale)]
    if sub["Market quote"].notna().any():
        view["Market quote"] = [_fmt_level(v) for v in view["Market quote"]]
    else:
        view = view.drop(columns=["Market quote"])
    if not stale.any():
        view = view.drop(columns=["Last date"])

    st.subheader(f"{cls}  ·  {len(sub)}")
    st.dataframe(
        _style(view, sub["kind"], stale),
        hide_index=True, width="stretch", column_config=COLUMN_CONFIG, placeholder="–",
        height=min(38 + 35 * len(view), 38 + 35 * 30),
    )
