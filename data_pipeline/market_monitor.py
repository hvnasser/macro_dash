"""
Market Monitor — one row per asset: level, period changes, z-score, 52w range
==============================================================================

DISPLAY CONVENTIONS
-------------------
FX        Shown as USD vs the currency (up = stronger USD). Pairs quoted as
          "USD per XXX" (EURUSD, GBPUSD…) are inverted; "XXX per USD" pairs are
          kept; crosses without USD (e.g. EURCHF) are shown as quoted.
Changes   % for prices · bps for Rates and Credit spreads (%-quoted) ·
          points for volatility indices (VIX, VVIX, MOVE).
          ETFs use the dividend-adjusted close for returns (total return).
          Look-backs are calendar-based (1W = 7 days, 1M, 3M, 1Y); YTD is vs the
          last price of the previous year.
z-scores  For each period: the move / (daily std over the last year × √n), n =
          number of observations in the period (log returns for prices).

dividends Shown on the ex-date, the day the price drops by it. Not stored separately:
          the amount is the step in the adj_close/close factor between the last two prices.

MISSING PRICES (monitor rule)
-----------------------------
Each asset is measured from its OWN last real price on or before the as-of
date: 1D is vs its previous real price, period bases are its last price on or
before the target date. A holiday therefore shows the asset's last actual move,
not a carried-forward zero. A row is flagged stale only when its last price is
older than its source normally lags (EXPECTED_LAG weekdays).
"""

from __future__ import annotations

import re

import numpy as np
import pandas as pd

from data_pipeline.markets import BY_ID, Asset

PERIODS = {"1D": None, "1W": pd.DateOffset(days=7), "1M": pd.DateOffset(months=1),
           "3M": pd.DateOffset(months=3), "YTD": "ytd", "1Y": pd.DateOffset(years=1)}
SPARK_OBS = 63
EXPECTED_LAG = {"fred": 2, "yahoo": 1, "di": 1}   # weekdays a source may lag before "stale"


def fx_inverted(a: Asset) -> bool:
    return a.asset_class == "FX" and bool(re.fullmatch(r"USD per [A-Z]{3}", a.quote))


def display_name(a: Asset) -> str:
    return f"USD{a.quote[-3:]}" if fx_inverted(a) else a.name


def change_kind(a: Asset) -> str:
    if a.asset_class in ("Rates", "Credit") and a.unit == "%":
        return "bps"
    if a.subclass == "Volatility":
        return "pts"
    return "pct"


def _change(kind: str, base: float, now: float) -> float:
    if pd.isna(base) or pd.isna(now):
        return np.nan
    if kind == "pct":
        return (now / base - 1) * 100
    return (now - base) * (100 if kind == "bps" else 1)


def dividend_1d(g: pd.DataFrame) -> tuple[float, float]:
    """(amount in price units, % of previous close) that went ex on the last date of g; NaN if none."""
    if len(g) < 2 or g["adj_close"].iloc[-2:].isna().any():
        return np.nan, np.nan
    f = (g["adj_close"] / g["close"]).iloc[-2:]
    share = 1 - f.iloc[0] / f.iloc[1]
    if share < 1e-5:                    # rounding noise is ~1e-7; the smallest real ones are ~5e-5
        return np.nan, np.nan
    return share * g["close"].iloc[-2], share * 100


def monitor_table(long: pd.DataFrame, asof: pd.Timestamp | None = None) -> pd.DataFrame:
    """long: asset_id, ref_date, close, adj_close (enough history for 1Y + z-score)."""
    long = long[long["asset_id"].isin(BY_ID)]
    asof = pd.Timestamp(asof) if asof is not None else long["ref_date"].max()
    long = long[long["ref_date"] <= asof].sort_values("ref_date")

    rows = []
    for aid, g in long.groupby("asset_id"):
        a = BY_ID[aid]
        inv, kind = fx_inverted(a), change_kind(a)
        g = g.set_index("ref_date")
        level = (1 / g["close"]) if inv else g["close"]
        ret = g["adj_close"].fillna(g["close"])
        ret = (1 / ret) if inv else ret
        series = ret if kind == "pct" else level
        ref = level.index[-1]
        last = level.iloc[-1]

        row = {"asset_id": aid, "Asset": display_name(a), "Class": a.display_class, "Subclass": a.subclass,
               "Country": a.country, "Region": a.region, "Last": last,
               "Market quote": g["close"].iloc[-1] if inv else np.nan, "kind": kind}
        daily = (np.log(series).diff() * 100) if kind == "pct" else series.diff() * (100 if kind == "bps" else 1)
        sd = daily.iloc[-253:-1].std()
        now = series.iloc[-1]
        for label, back in PERIODS.items():
            if back is None:
                base_date = series.index[-2] if len(series) > 1 else None
            else:
                target = pd.Timestamp(asof.year - 1, 12, 31) if back == "ytd" else ref - back
                before = series.index[series.index <= target]
                base_date = before[-1] if len(before) else None
            base = series.loc[base_date] if base_date is not None else np.nan
            row[label] = _change(kind, base, now)
            # z: the move vs what 1y of daily volatility implies over the same number of observations
            n = int((series.index > base_date).sum()) if base_date is not None else 0
            move = (np.log(now / base) * 100 if kind == "pct" else row[label]) if n else np.nan
            row[f"z {label}"] = move / (sd * np.sqrt(n)) if n and sd and pd.notna(sd) and pd.notna(move) else np.nan

        yr = level.loc[ref - pd.DateOffset(years=1):]
        lo, hi = yr.min(), yr.max()
        row["52w range"] = (last - lo) / (hi - lo) * 100 if hi > lo else np.nan
        row["52w low"], row["52w high"] = lo, hi
        row["Trend 3M"] = level.iloc[-SPARK_OBS:].round(6).tolist()

        lag = len(pd.bdate_range(ref, asof)) - 1
        row["Last date"] = ref.date()
        row["stale_days"] = lag
        row["stale"] = lag > EXPECTED_LAG.get(a.source, 1)
        row["div"], row["div %"] = dividend_1d(g)
        row["unit"] = a.unit
        rows.append(row)
    return pd.DataFrame(rows)
