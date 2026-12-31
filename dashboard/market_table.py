"""Heatmap and tables shared by the Market Monitor and Stocks pages."""

import html
from datetime import date

import pandas as pd
import streamlit as st

from data_pipeline import markets
from data_pipeline.market_monitor import PERIODS
from data_pipeline.stocks import STOCK_PREFIX

CHANGE_COLS = list(PERIODS)
Z_COLS = [f"z {p}" for p in PERIODS]
UP, DOWN = "#1a9850", "#d73027"


@st.cache_data(ttl=600)
def _user_assets() -> list[dict]:
    return markets.fetch_user_assets()


def refresh_catalog() -> None:
    """Make the tickers added by the user part of the catalog; call at the top of a page."""
    markets.set_user_assets(_user_assets())


def default_asof(last_dates: list[date]) -> date:
    """Latest date that at least half of the assets have reached. Asia's close is stored hours before
    the others', so the newest date alone could hold only Asian prices."""
    return sorted(last_dates, reverse=True)[(len(last_dates) - 1) // 2]


def fmt_dividend(amount: float) -> str:
    """At least 2 decimals, up to 4 when the amount needs them (0.51, 0.0725, 26.15)."""
    whole, dec = f"{amount:.4f}".split(".")
    return f"{int(whole):,}.{dec.rstrip('0').ljust(2, '0')}"


def fmt_level(v: float) -> str:
    if pd.isna(v):
        return " "
    if abs(v) >= 1000:
        return f"{v:,.0f}"
    if abs(v) >= 10:
        return f"{v:,.2f}"
    return f"{v:.4f}"


def style_table(df: pd.DataFrame, kinds: pd.Series, stale: pd.Series):
    sty = df.style
    for kind, fmt in (("pct", "{:+.2f}%"), ("bps", "{:+.0f}"), ("pts", "{:+.2f}")):
        rows = kinds.index[kinds == kind]
        if len(rows):
            sty = sty.format(fmt, subset=pd.IndexSlice[rows, CHANGE_COLS], na_rep="–")
    sty = sty.format(fmt_level, subset=["Last"])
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
    "Dividend": st.column_config.TextColumn(
        help="Went ex-dividend on the latest day: amount per share and % of the previous close. "
             "The 1D change already includes it."),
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


def _unit(r) -> str:
    return f" {r['unit']}" if r["unit"] not in ("index", None) else ""


def render_heatmap(df: pd.DataFrame) -> None:
    """Tiles ordered by z 1D (most positive first): z large, the 1D move small."""
    tiles = []
    for r in df.sort_values("z 1D", ascending=False, na_position="last").to_dict("records"):
        bg, fg = _tile_colour(r["z 1D"])
        z = "–" if pd.isna(r["z 1D"]) else ("0.0" if abs(r["z 1D"]) < 0.05 else f"{r['z 1D']:+.1f}")
        tip = html.escape(f"{r['Asset']} · {r['Class']} / {r['Subclass'].removeprefix(STOCK_PREFIX)} · last {fmt_level(r['Last'])}"
                          + (f" at {r['Time']} BRT" if r.get("Time") else "")
                          + (f" · ex-dividend {fmt_dividend(r['div'])}{_unit(r)} ({r['div %']:.2f}%)"
                             if pd.notna(r["div"]) else "")
                          + (f" · stale since {r['Last date']}" if r["stale"] else ""))
        badge = f'<span class="mm-div">D {fmt_dividend(r["div"])}</span>' if pd.notna(r["div"]) else ""
        tiles.append(
            f'<div class="mm-tile" title="{tip}" style="background:{bg};color:{fg};'
            f'{"opacity:0.45;" if r["stale"] else ""}">'
            f'<div class="mm-head"><span class="mm-name">{html.escape(r["Asset"])}</span>{badge}</div>'
            f'<div class="mm-z">{z}</div>'
            f'<div class="mm-move">{_fmt_move(r["1D"], r["kind"])}</div></div>'
        )
    st.markdown(
        "<style>"
        ".mm-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(112px,1fr));gap:4px;margin-bottom:8px}"
        ".mm-tile{border-radius:6px;padding:6px 7px;line-height:1.15;min-height:64px}"
        ".mm-head{display:flex;gap:4px;justify-content:space-between;align-items:center}"
        ".mm-div{font-size:10px;font-weight:700;white-space:nowrap;padding:1px 4px;border-radius:4px;"
        "background:#ffe08a;color:#4a3500}"
        ".mm-name{font-size:11px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}"
        ".mm-z{font-size:20px;font-weight:700}"
        ".mm-move{font-size:11px;opacity:0.9}"
        "</style>"
        f'<div class="mm-grid">{"".join(tiles)}</div>',
        unsafe_allow_html=True,
    )


def render_section(title: str, sub: pd.DataFrame, intraday: bool, id_cols: list[str], expanded: bool = False) -> None:
    """One collapsible table, biggest positive 1D surprise first (click a header to re-sort)."""
    if sub.empty:
        return
    order = {a.asset_id: i for i, a in enumerate(markets.ASSETS)}
    sub = (sub.assign(_o=sub["asset_id"].map(order))
           .sort_values(["z 1D", "_o"], ascending=[False, True], na_position="last").reset_index(drop=True))
    stale = sub["stale"].astype(bool)
    sub["Dividend"] = [f"{fmt_dividend(r['div'])}{_unit(r)} ({r['div %']:.2f}%)" if pd.notna(r["div"]) else " "
                       for r in sub.to_dict("records")]
    view = sub[["Asset", "Dividend", *id_cols, "Last", "Time", "Market quote", *CHANGE_COLS, *Z_COLS,
                "52w range", "Trend 3M", "Last date"]].copy()
    if sub["div"].isna().all():
        view = view.drop(columns=["Dividend"])
    if not intraday:
        view = view.drop(columns=["Time"])
    view["Last date"] = [str(d) if s_ else " " for d, s_ in zip(view["Last date"], stale)]
    if sub["Market quote"].notna().any():
        view["Market quote"] = [fmt_level(v) for v in view["Market quote"]]
    else:
        view = view.drop(columns=["Market quote"])
    if not stale.any():
        view = view.drop(columns=["Last date"])

    with st.expander(f"**{title}**  ·  {len(sub)}", expanded=expanded):
        st.dataframe(
            style_table(view, sub["kind"], stale),
            hide_index=True, width="stretch", column_config=COLUMN_CONFIG, placeholder="–",
            height=min(38 + 35 * len(view), 38 + 35 * 30),
        )
