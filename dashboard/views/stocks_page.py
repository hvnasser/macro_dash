"""
Stocks — daily / intraday monitor for single stocks, with user-added tickers
"""

import os
import sys
from datetime import date, datetime, timedelta

import pandas as pd
import streamlit as st

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from dashboard.live_store import stocks_live_store
from dashboard.market_table import refresh_catalog, render_heatmap, render_section
from data_pipeline import market_live, markets
from data_pipeline.market_monitor import monitor_table
from data_pipeline.stocks import SECTORS, STOCK_PREFIX, TickerError

st.set_page_config(page_title="Stocks", layout="wide")

MARKET_NAMES = {"BR": "Brazil (B3)", "US": "United States"}


@st.cache_data(ttl=3600, show_spinner="Loading prices…")
def _load(ids: tuple, start: date) -> pd.DataFrame:
    return markets.load_prices(list(ids), start=start)


@st.cache_data(ttl=3600)
def _latest_date(ids: tuple) -> date | None:
    rows = (markets.get_client().table("market_prices_latest").select("asset_id, last_date")
            .in_("asset_id", list(ids)).execute().data)
    return max((date.fromisoformat(r["last_date"]) for r in rows), default=None)


refresh_catalog()
st.title("Stocks")

# ---------------------------------------------------------------------------
# Add / remove tickers
# ---------------------------------------------------------------------------
for level, text in st.session_state.pop("stock_msgs", []):
    getattr(st, level)(text)

with st.expander("➕ Add or remove tickers"):
    with st.form("add_ticker", clear_on_submit=True):
        c1, c2 = st.columns([4, 1], vertical_alignment="bottom")
        raw = c1.text_input("Tickers to add (Yahoo codes, separated by commas)", placeholder="ITSA4, INTC, 7203.T",
                            help="B3 codes work without the .SA suffix. For other exchanges use Yahoo's code, "
                                 "e.g. 7203.T (Tokyo), MC.PA (Paris). Stocks and ETFs only.")
        submitted = c2.form_submit_button("Add", type="primary", width="stretch")
    if submitted:
        msgs = []
        for t in dict.fromkeys(x.strip() for x in raw.replace(";", ",").replace(" ", ",").split(",") if x.strip()):
            with st.spinner(f"Downloading {t.upper()}…"):
                try:
                    a, n = markets.add_ticker(t)
                    msgs.append(("success", f"Added **{a.name}** — {a.subclass.removeprefix(STOCK_PREFIX)}, "
                                            f"{a.country}, {n:,} days of prices."))
                except TickerError as e:
                    msgs.append(("warning", str(e)))
                except Exception as e:
                    msgs.append(("error", f"{t.upper()}: could not be saved ({type(e).__name__}: {e})"))
        if msgs:
            st.session_state.stock_msgs = msgs
            st.cache_data.clear()
            st.rerun()
    st.caption("The full history is saved to the database. From then on the ticker is updated by the daily job and "
               "is available in Market Charts (performance, rankings, ratios, correlations, portfolio).")

    mine = {a.asset_id: a.name for a in markets.ASSETS if a.is_stock and a.asset_id not in markets.CATALOG_IDS}
    if mine:
        c1, c2 = st.columns([4, 1], vertical_alignment="bottom")
        gone = c1.selectbox("Tickers you added", list(mine), format_func=mine.get)
        if c2.button("Remove", width="stretch", help="Deletes the ticker and its stored prices."):
            markets.remove_ticker(gone)
            st.session_state.stock_msgs = [("success", f"Removed **{mine[gone]}** and its prices.")]
            st.cache_data.clear()
            st.rerun()

STOCKS = [a for a in markets.ASSETS if a.is_stock]
IDS = tuple(a.asset_id for a in STOCKS)
latest = _latest_date(IDS)
if latest is None:
    st.info("No stock prices yet. Go to **Update Data → ⑦ Market prices** and click the download button once.")
    st.stop()

# ---------------------------------------------------------------------------
# Sidebar
# ---------------------------------------------------------------------------
st.sidebar.header("Stocks")
intraday = st.sidebar.radio("Prices", ["Daily close", "Intraday"], horizontal=True,
                            help="Intraday: delayed Yahoo quotes, fetched only when you click the button, kept in "
                                 "memory and never saved.") == "Intraday"
today = datetime.now(markets.BRT).date()
if intraday:
    asof = today
    st.sidebar.caption(f"As of **today ({today:%d/%m/%Y})**")
else:
    asof = st.sidebar.date_input("As of", value=latest, max_value=latest)
countries = list(dict.fromkeys(a.country for a in STOCKS))
country_sel = st.sidebar.multiselect("Market", countries, default=countries,
                                     format_func=lambda c: MARKET_NAMES.get(c, c),
                                     help="Where the stock is listed: ADRs count as United States.")
present = {a.subclass.removeprefix(STOCK_PREFIX) for a in STOCKS}
sectors = [s for s in SECTORS if s in present]
sector_sel = st.sidebar.multiselect("Sector", sectors, default=sectors)
search = st.sidebar.text_input("Search", placeholder="e.g. PETR4, Nvidia")
group = st.sidebar.radio("Group tables by", ["Market", "Sector"], horizontal=True)

# ---------------------------------------------------------------------------
# Data
# ---------------------------------------------------------------------------
long = _load(IDS, asof - timedelta(days=420))
quote_times: dict[str, datetime] = {}
if intraday:
    store = stocks_live_store()
    c1, c2 = st.columns([1, 3])
    if c1.button("🔄 Update intraday prices", type="primary"):
        with st.spinner("Fetching intraday quotes from Yahoo…"):
            store["quotes"], store["fetched_at"] = market_live.fetch_intraday(STOCKS)
    if store["quotes"] is None:
        st.info("Click **🔄 Update intraday prices** to fetch delayed quotes. Nothing is saved to the database.")
        st.stop()
    quotes = store["quotes"][store["quotes"]["asset_id"].isin(IDS)]
    long, _ = market_live.with_live(long, quotes, today)
    quote_times = {r.asset_id: r.quote_time for r in quotes.itertuples() if r.quote_time.date() == today}
    c2.caption(f"Quotes fetched at **{store['fetched_at']:%d/%m %H:%M:%S} BRT** · {len(quote_times)} stocks with a "
               "quote from today · US close to real time, B3 ~15 min late · quote time in the **Time** column.")

table = monitor_table(long, pd.Timestamp(asof)) if not long.empty else pd.DataFrame()
if table.empty:
    st.warning("No prices for this date range.")
    st.stop()
table["Time"] = table["asset_id"].map(lambda a: f"{quote_times[a]:%H:%M}" if a in quote_times else None)
table["Sector"] = table["Subclass"].str.removeprefix(STOCK_PREFIX)
table["Market"] = table["Country"].map(lambda c: MARKET_NAMES.get(c, c))
table = table[table["Country"].isin(country_sel) & table["Sector"].isin(sector_sel)]
if search:
    table = table[table["Asset"].str.contains(search, case=False, regex=False)]

st.caption(
    f"As of **{asof:%d/%m/%Y}**{' — **intraday**' if intraday else ''} · Prices in each stock's local currency; "
    "changes in % **including dividends** · each stock is measured from its own last close · z = the move in standard "
    "deviations implied by the last year's daily volatility (|z| ≥ 2 highlighted) · gray = stale price."
)
if table.empty:
    st.info("No stock matches these filters.")
    st.stop()

# ---------------------------------------------------------------------------
# Heatmap and tables
# ---------------------------------------------------------------------------
st.subheader("1D z-score heatmap")
current = table["asset_id"].isin(quote_times) if intraday else table["Last date"] == asof
st.caption(("Stocks with a quote from today" if intraday else f"Stocks with a close on {asof:%d/%m/%Y}")
           + f" ({int(current.sum())} of {len(table)}), ordered by z 1D (largest positive first). "
           "Large number = z; small = the 1D move. Colour saturates at ±3σ. Hover for details.")
render_heatmap(table[current])
st.divider()

st.caption("Click a section to expand it.")
other = "Sector" if group == "Market" else "Market"
keys = [MARKET_NAMES.get(c, c) for c in countries] if group == "Market" else sectors
for key in keys:
    render_section(key, table[table[group] == key], intraday, [other])
