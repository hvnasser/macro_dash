"""
Market Monitor — daily cross-asset snapshot
"""

import html
import os
import sys
from datetime import date, datetime, timedelta

import pandas as pd
import streamlit as st

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from dashboard.live_store import live_store, market_live_store
from data_pipeline import market_live, markets
from data_pipeline.di_live import build_live_curve, quote_time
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
mode = st.sidebar.radio("Prices", ["Daily close", "Intraday"], horizontal=True,
                        help="Intraday: delayed Yahoo quotes (+ live DI from the DI page), fetched only when you "
                             "click the button, kept in memory and never saved.")
intraday = mode == "Intraday"
today = datetime.now(markets.BRT).date()
if intraday:
    asof = today
    st.sidebar.caption(f"As of **today ({today:%d/%m/%Y})**")
else:
    asof = st.sidebar.date_input("As of", value=latest, max_value=latest)
classes = st.sidebar.multiselect("Class", CLASS_ORDER, default=CLASS_ORDER)
regions = sorted({a.region for a in markets.ASSETS})
region_sel = st.sidebar.multiselect("Region", regions, default=regions)
search = st.sidebar.text_input("Search", placeholder="e.g. BRL, gold, XL")

mstore = market_live_store()
quote_times: dict[str, datetime] = {}
long = _load(asof - timedelta(days=420))
if intraday:
    c1, c2 = st.columns([1, 3])
    if c1.button("🔄 Update intraday prices", type="primary"):
        with st.spinner("Fetching intraday quotes from Yahoo…"):
            q, fetched = market_live.fetch_intraday()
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

def _fmt_move(v: float, kind: str) -> str:
    if pd.isna(v):
        return "–"
    return {"pct": f"{v:+.2f}%", "bps": f"{v:+.0f} bps", "pts": f"{v:+.2f} pts"}[kind]


def _tile_colour(z: float) -> tuple[str, str]:
    """Background and text colour for a z-score: green up, red down, capped at ±3σ."""
    if pd.isna(z):
        return "#e0e0e0", "#555"
    if abs(z) < 0.05:
        return "#eeeeee", "#1a1a1a"
    t = min(abs(z), 3) / 3
    base = (26, 152, 80) if z > 0 else (215, 48, 39)
    rgb = tuple(round(255 + (c - 255) * (0.12 + 0.88 * t)) for c in base)
    return f"rgb{rgb}", ("#fff" if t > 0.55 else "#1a1a1a")


def render_heatmap(df: pd.DataFrame) -> None:
    """Tiles ordered by z 1D (most positive first): z large, the 1D move small."""
    tiles = []
    for r in df.sort_values("z 1D", ascending=False, na_position="last").to_dict("records"):
        bg, fg = _tile_colour(r["z 1D"])
        z = "–" if pd.isna(r["z 1D"]) else ("0.0" if abs(r["z 1D"]) < 0.05 else f"{r['z 1D']:+.1f}")
        tip = html.escape(f"{r['Asset']} · {r['Class']} / {r['Subclass']} · last {_fmt_level(r['Last'])}"
                          + (f" at {r['Time']} BRT" if r.get("Time") else "")
                          + (f" · stale since {r['Last date']}" if r["stale"] else ""))
        tiles.append(
            f'<div class="mm-tile" title="{tip}" style="background:{bg};color:{fg};'
            f'{"opacity:0.45;" if r["stale"] else ""}">'
            f'<div class="mm-name">{html.escape(r["Asset"])}</div>'
            f'<div class="mm-z">{z}</div>'
            f'<div class="mm-move">{_fmt_move(r["1D"], r["kind"])}</div></div>'
        )
    st.markdown(
        "<style>"
        ".mm-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(112px,1fr));gap:4px;margin-bottom:8px}"
        ".mm-tile{border-radius:6px;padding:6px 7px;line-height:1.15;min-height:64px}"
        ".mm-name{font-size:11px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}"
        ".mm-z{font-size:20px;font-weight:700}"
        ".mm-move{font-size:11px;opacity:0.9}"
        "</style>"
        f'<div class="mm-grid">{"".join(tiles)}</div>',
        unsafe_allow_html=True,
    )


st.subheader("1D z-score heatmap")
current = (table["asset_id"].isin(quote_times) if intraday
           else table["Last date"] == asof)
st.caption(("Assets with an intraday quote from today" if intraday else f"Assets with a close on {asof:%d/%m/%Y}")
           + f" ({int(current.sum())} of {len(table)}; the rest are only in the tables), ordered by z 1D "
           "(largest positive first). Large number = z; small = the 1D move. Colour saturates at ±3σ. "
           "Hover for details.")
render_heatmap(table[current])
st.divider()


order = {a.asset_id: i for i, a in enumerate(markets.ASSETS)}
EQ_SECTOR_SUBCLASSES = {"Sector ETF", "Thematic ETF", "Strategy ETF"}
SECTIONS = [
    ("Equity — indices, country & global ETFs",
     lambda t: (t["Class"] == "Equity") & ~t["Subclass"].isin(EQ_SECTOR_SUBCLASSES)),
    ("Equity — US sectors, themes & strategies",
     lambda t: (t["Class"] == "Equity") & t["Subclass"].isin(EQ_SECTOR_SUBCLASSES)),
    *[(cls, lambda t, c=cls: t["Class"] == c) for cls in CLASS_ORDER if cls != "Equity"],
]

st.caption("Click a section to expand it.")
for title, pick in SECTIONS:
    sub = table[pick(table)].copy()
    if sub.empty:
        continue
    sub["_o"] = sub["asset_id"].map(order)
    # Default order: biggest positive 1D surprise first (click any header to re-sort)
    sub = sub.sort_values(["z 1D", "_o"], ascending=[False, True], na_position="last").reset_index(drop=True)
    stale = sub["stale"].astype(bool)
    view = sub[["Asset", "Subclass", "Country", "Last", "Time", "Market quote", *CHANGE_COLS, *Z_COLS,
                "52w range", "Trend 3M", "Last date"]].copy()
    if not intraday:
        view = view.drop(columns=["Time"])
    view["Last date"] = [str(d) if s_ else " " for d, s_ in zip(view["Last date"], stale)]
    if sub["Market quote"].notna().any():
        view["Market quote"] = [_fmt_level(v) for v in view["Market quote"]]
    else:
        view = view.drop(columns=["Market quote"])
    if not stale.any():
        view = view.drop(columns=["Last date"])

    with st.expander(f"**{title}**  ·  {len(sub)}", expanded=False):
        st.dataframe(
            _style(view, sub["kind"], stale),
            hide_index=True, width="stretch", column_config=COLUMN_CONFIG, placeholder="–",
            height=min(38 + 35 * len(view), 38 + 35 * 30),
        )
