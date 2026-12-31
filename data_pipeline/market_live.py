"""
Intraday market quotes — Yahoo, never stored
=============================================

Same logic as the live DI curve: a snapshot fetched only when the user clicks,
kept in memory, never written to Supabase.

SOURCES
-------
yahoo  last 5-minute bar of the last few days per ticker. Delays depend on the
       exchange (US stocks/indices ~real time, futures and many non-US exchanges
       10–20 min, B3 ~15 min), so every quote keeps its own timestamp.
di     Brazil 2Y/10Y interpolated from the live DI snapshot of the DI page.
fred   no intraday: US 2Y and credit spreads keep their last close.

A quote counts as "today" when its timestamp falls on today's date in BRT.
"""

from __future__ import annotations

import time as _time
from datetime import date, datetime

import numpy as np
import pandas as pd

from data_pipeline.markets import ASSETS, BRT, Asset, _flat_forward


# Yahoo's intraday feed for these is too unreliable (frequent bad prints); they keep
# their last daily close in intraday mode.
NO_INTRADAY = {"FX_CL_USDCLP", "FX_CO_USDCOP"}


def fetch_intraday(assets: list[Asset] | None = None, chunk: int = 40) -> tuple[pd.DataFrame, datetime]:
    """Returns (quotes[asset_id, price, quote_time (BRT), dividend], fetched_at).

    dividend: amount going ex in the session of the quote (0 if none).
    """
    import yfinance as yf

    assets = [a for a in (assets or ASSETS) if a.source == "yahoo" and a.asset_id not in NO_INTRADAY]
    fetched_at = datetime.now(BRT)
    rows = []
    for i in range(0, len(assets), chunk):
        batch = assets[i:i + chunk]
        data = yf.download([a.ticker for a in batch], period="5d", interval="5m", progress=False,
                           group_by="ticker", auto_adjust=False, prepost=False, actions=True, threads=True)
        if data.empty:
            continue
        if not isinstance(data.columns, pd.MultiIndex):
            data = pd.concat({batch[0].ticker: data}, axis=1)
        for a in batch:
            try:
                d = data[a.ticker]
                c = d["Close"].dropna()
            except KeyError:
                continue
            if len(c):
                # Yahoo puts it on the session's first bar; 12h back covers one session, in any time zone
                div = d["Dividends"].loc[c.index[-1] - pd.Timedelta(hours=12):].sum() if "Dividends" in d else 0.0
                rows.append({"asset_id": a.asset_id, "price": float(c.iloc[-1]),
                             "quote_time": c.index[-1].tz_convert(BRT), "dividend": float(div)})
        _time.sleep(0.5)
    return pd.DataFrame(rows, columns=["asset_id", "price", "quote_time", "dividend"]), fetched_at


def di_rates(curve: pd.DataFrame, quote_time: datetime) -> pd.DataFrame:
    """Brazil 2Y/10Y (%) from a live DI curve (columns du, rate_252), same interpolation as daily."""
    c = curve.sort_values("du")
    du, r = c["du"].to_numpy(int), c["rate_252"].to_numpy(float)
    if len(du) < 2:
        return pd.DataFrame(columns=["asset_id", "price", "quote_time"])
    return pd.DataFrame([
        {"asset_id": aid, "price": _flat_forward(du, r, target) * 100, "quote_time": quote_time}
        for aid, target in (("RT_BR_2Y", 504), ("RT_BR_10Y", 2520))
    ])


def with_live(long: pd.DataFrame, quotes: pd.DataFrame, today: date) -> tuple[pd.DataFrame, set[str]]:
    """Append today's live quotes to the stored history (replacing any stored row for today).

    The live adj_close keeps the latest stored adj/close factor; on an ex-dividend day the
    factor steps up by the dividend, so the 1D change includes it (as the daily data does).
    Returns (augmented long, asset_ids that have a quote from today).
    """
    q = quotes[quotes["quote_time"].map(lambda t: t.date() == today)]
    if q.empty:
        return long, set()
    ts = pd.Timestamp(today)
    hist = long[long["ref_date"] < ts].sort_values("ref_date")
    last = hist.groupby("asset_id").tail(1).set_index("asset_id")
    factor = (last["adj_close"] / last["close"]).replace([np.inf, -np.inf], np.nan)
    if "dividend" in q:
        div = q.set_index("asset_id")["dividend"].fillna(0.0)
        factor = factor / (1 - (div / last["close"]).reindex(factor.index).fillna(0.0))
    live = pd.DataFrame({
        "asset_id": q["asset_id"].values,
        "ref_date": ts,
        "close": q["price"].values,
        "adj_close": q["price"].values * q["asset_id"].map(factor).fillna(1.0).values,
    })
    keep = long[~((long["ref_date"] == ts) & long["asset_id"].isin(live["asset_id"]))]
    return pd.concat([keep, live], ignore_index=True), set(live["asset_id"])
