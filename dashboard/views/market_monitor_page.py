"""
Market Monitor — daily cross-asset snapshot
"""

import os
import sys
from datetime import date, datetime, timedelta

import pandas as pd
import streamlit as st

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from dashboard.live_store import live_store, market_live_store
from dashboard.market_table import default_asof, render_heatmap, render_section
from data_pipeline import market_live, markets
from data_pipeline.di_live import build_live_curve, quote_time
from data_pipeline.market_monitor import monitor_table

st.set_page_config(page_title="Market Monitor", layout="wide")

CLASS_ORDER = ["Equity", "FX", "Rates", "Credit", "Commodity", "Others"]
ASSETS = [a for a in markets.ASSETS if not a.is_stock]   # stocks have their own page


@st.cache_data(ttl=3600, show_spinner="Loading prices…")
def _load(start: date) -> pd.DataFrame:
    return markets.load_prices([a.asset_id for a in ASSETS], start=start)


@st.cache_data(ttl=3600)
def _last_dates() -> list[date]:
    ids = {a.asset_id for a in ASSETS}
    rows = markets.get_client().table("market_prices_latest").select("asset_id, last_date").execute().data
    return [date.fromisoformat(r["last_date"]) for r in rows if r["asset_id"] in ids]


last_dates = _last_dates()
if not last_dates:
    st.title("Market Monitor")
    st.info("No market prices yet. Go to **Update Data → ⑦ Market prices** and download them.")
    st.stop()

# ---------------------------------------------------------------------------
# Sidebar
# ---------------------------------------------------------------------------
st.sidebar.header("Market Monitor")
mode = st.sidebar.radio("Prices", ["Daily close", "Intraday"], horizontal=True,
                        help="Intraday: delayed Yahoo quotes (+ live DI from the DI page), fetched only when you "
                             "click the button, kept in memory and never saved.")
intraday = mode == "Intraday"
today = datetime.now(markets.BRT).date()
if intraday:
    asof = today
    st.sidebar.caption(f"As of **today ({today:%d/%m/%Y})**")
else:
    asof = st.sidebar.date_input("As of", value=default_asof(last_dates), max_value=max(last_dates),
                                help="Opens on the latest day that most assets have closed.")
classes = st.sidebar.multiselect("Class", CLASS_ORDER, default=CLASS_ORDER)
regions = sorted({a.region for a in ASSETS})
region_sel = st.sidebar.multiselect("Region", regions, default=regions)
search = st.sidebar.text_input("Search", placeholder="e.g. BRL, gold, XL")

mstore = market_live_store()
quote_times: dict[str, datetime] = {}
long = _load(asof - timedelta(days=420))
if intraday:
    c1, c2 = st.columns([1, 3])
    if c1.button("🔄 Update intraday prices", type="primary"):
        with st.spinner("Fetching intraday quotes from Yahoo…"):
            q, fetched = market_live.fetch_intraday(ASSETS)
        mstore["quotes"], mstore["fetched_at"] = q, fetched
    if mstore["quotes"] is None:
        st.title("Market Monitor")
        st.info("Click **🔄 Update intraday prices** to fetch delayed quotes. Nothing is saved to the database.")
        st.stop()
    quotes = mstore["quotes"]
    di = live_store()
    if di["quotes"] is not None and di["trade_date"] == today:
        curve = build_live_curve(di["quotes"], di["trade_date"], di["overrides"])
        quotes = pd.concat([quotes, market_live.di_rates(curve, quote_time(di["fetched_at"]))], ignore_index=True)
        di_note = f"Brazil DI from the DI page's live snapshot (~{quote_time(di['fetched_at']):%H:%M})."
    else:
        di_note = "Brazil DI: no live snapshot today — update it on the DI Curve page to include it."
    long, _ = market_live.with_live(long, quotes, today)
    quote_times = {r.asset_id: r.quote_time for r in quotes.itertuples() if r.quote_time.date() == today}
    c2.caption(f"Quotes fetched at **{mstore['fetched_at']:%H:%M:%S} BRT** · {len(quote_times)} assets with a "
               f"quote from today · delays vary by exchange (US ~real time, futures and most non-US 10–20 min) "
               f"· each asset's quote time is in the **Time** column · {di_note} "
               "FRED series (US 2Y, credit OAS) have no intraday price; USDCLP and USDCOP stay on their "
               "daily close (Yahoo's intraday feed for them is unreliable).")

table = monitor_table(long, pd.Timestamp(asof))
if table.empty:
    st.warning("No prices for this date range.")
    st.stop()
table["Time"] = table["asset_id"].map(lambda a: f"{quote_times[a]:%H:%M}" if a in quote_times else None)

table = table[table["Class"].isin(classes) & table["Region"].isin(region_sel)]
if search:
    table = table[table["Asset"].str.contains(search, case=False) | table["asset_id"].str.contains(search, case=False)]

# ---------------------------------------------------------------------------
# Header
# ---------------------------------------------------------------------------
st.title("Market Monitor")
st.caption(
    f"As of **{asof:%d/%m/%Y}**{' — **intraday**' if intraday else ''} · Changes in **%** for prices, **bps** for rates and credit spreads, "
    "**pts** for VIX/VVIX/MOVE · ETF returns include dividends · "
    "**FX shown as USD vs currency (+ = stronger USD)**; crosses without USD as quoted · "
    "Each asset is measured from its own last close (a holiday shows its last real move) · "
    "z = the move in standard deviations implied by the last year's daily volatility over that period "
    "(|z| ≥ 2 highlighted); tables are sorted by z 1D — click a header to re-sort · "
    "gray = price older than its source normally lags (FRED publishes 1–2 days late)."
)


st.subheader("1D z-score heatmap")
current = (table["asset_id"].isin(quote_times) if intraday
           else table["Last date"] == asof)
st.caption(("Assets with an intraday quote from today" if intraday else f"Assets with a close on {asof:%d/%m/%Y}")
           + f" ({int(current.sum())} of {len(table)}; the rest are only in the tables), ordered by z 1D "
           "(largest positive first). Large number = z; small = the 1D move. Colour saturates at ±3σ. "
           "**D** = went ex-dividend on that day, amount per share; it is already included in the 1D change. "
           "Hover for details.")
render_heatmap(table[current])
st.divider()


EQ_SECTOR_SUBCLASSES = {"Sector ETF", "Thematic ETF", "Strategy ETF"}
SECTIONS = [
    ("Equity — indices, country & global ETFs",
     lambda t: (t["Class"] == "Equity") & ~t["Subclass"].isin(EQ_SECTOR_SUBCLASSES)),
    ("Equity — US sectors, themes & strategies",
     lambda t: (t["Class"] == "Equity") & t["Subclass"].isin(EQ_SECTOR_SUBCLASSES)),
    *[(cls, lambda t, c=cls: t["Class"] == c) for cls in CLASS_ORDER if cls != "Equity"],
]

st.caption("Click a section to expand it. Single stocks are on the **Stocks** page.")
for title, pick in SECTIONS:
    render_section(title, table[pick(table)], intraday, ["Subclass", "Country"])
