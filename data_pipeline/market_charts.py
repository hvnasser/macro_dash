"""
Market charts — series transforms for the Charts page
======================================================

Display direction follows the Monitor: FX as USD vs currency (pairs quoted
"USD per XXX" inverted). Ratios and spreads use the market quote, so e.g.
"Ibovespa in USD" = IBOV / USDBRL.

Gaps: series sit on a Mon–Fri calendar with the last value carried forward up
to FILL_LIMIT weekdays (holidays). Daily changes for correlations are taken
WITHOUT the carry-forward, so a holiday adds no artificial zero-return day.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from data_pipeline.market_monitor import change_kind, display_name, fx_inverted
from data_pipeline.markets import BY_ID, FILL_LIMIT


@dataclass(frozen=True)
class Derived:
    name: str
    a: str
    b: str
    op: str        # "ratio" or "spread" (A − B; in bps when both are % yields/spreads)


DERIVED = [
    Derived("US 10Y − 2Y (bps)", "RT_US_10Y", "RT_US_2Y", "spread"),
    Derived("Brazil DI 10Y − 2Y (bps)", "RT_BR_10Y", "RT_BR_2Y", "spread"),
    Derived("Brazil 2Y − US 2Y (bps)", "RT_BR_2Y", "RT_US_2Y", "spread"),
    Derived("US HY − IG OAS (bps)", "CR_US_HY", "CR_US_IG", "spread"),
    Derived("Copper / Gold", "CM_COPPER", "CM_GOLD", "ratio"),
    Derived("Discretionary / Staples (XLY/XLP)", "EQ_US_XLY", "EQ_US_XLP", "ratio"),
    Derived("Small / Large caps (Russell 2000 / S&P 500)", "EQ_US_RUT", "EQ_US_SPX", "ratio"),
    Derived("High yield / IG bonds (HYG/LQD)", "CR_US_HYG", "CR_US_LQD", "ratio"),
    Derived("Semis / S&P 500 (SMH/SPX)", "EQ_US_SMH", "EQ_US_SPX", "ratio"),
    Derived("Ibovespa in USD (IBOV / USDBRL)", "EQ_BR_IBOV", "FX_BR_USDBRL", "ratio"),
    Derived("Momentum vs market (MTUM / S&P 500)", "EQ_ST_MTUM", "EQ_US_SPX", "ratio"),
    Derived("Value vs growth (IWD / IWF)", "EQ_ST_IWD", "EQ_ST_IWF", "ratio"),
    Derived("Breadth: equal vs cap weight (RSP / S&P 500)", "EQ_ST_RSP", "EQ_US_SPX", "ratio"),
    Derived("Risk-on/off: high beta vs min vol (SPHB / USMV)", "EQ_ST_SPHB", "EQ_ST_USMV", "ratio"),
    Derived("Credit vs Treasuries (LQD / IEF)", "CR_US_LQD", "RT_US_IEF", "ratio"),
    Derived("Stocks vs long bonds (S&P 500 / TLT)", "EQ_US_SPX", "RT_US_TLT", "ratio"),
    Derived("Gold / Silver", "CM_GOLD", "CM_SILVER", "ratio"),
]


def label(asset_id: str) -> str:
    return display_name(BY_ID[asset_id])


def wide(long: pd.DataFrame, col: str = "close", display: bool = True, fill: bool = True) -> pd.DataFrame:
    """Mon–Fri panel of `col`; FX inverted to USD-vs-currency when display=True."""
    if long.empty:
        return pd.DataFrame()
    if col == "adj_close":
        long = long.assign(adj_close=long["adj_close"].fillna(long["close"]))
    w = long.pivot(index="ref_date", columns="asset_id", values=col).sort_index()
    w = w.reindex(pd.bdate_range(w.index.min(), w.index.max()))
    if fill:
        w = w.ffill(limit=FILL_LIMIT)
    if display:
        for aid in w.columns:
            if fx_inverted(BY_ID[aid]):
                w[aid] = 1 / w[aid]
    return w


def performance(level: pd.DataFrame, total_return: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(rebased prices = 100 at the first common date, change since start for bps/pts assets)."""
    reb, chg = {}, {}
    for aid in level.columns:
        kind = change_kind(BY_ID[aid])
        if kind == "pct":
            s = total_return[aid].dropna()
            if not s.empty:
                reb[aid] = s / s.iloc[0] * 100
        else:
            s = level[aid].dropna()
            if not s.empty:
                chg[aid] = (s - s.iloc[0]) * (100 if kind == "bps" else 1)
    return pd.DataFrame(reb), pd.DataFrame(chg)


def derived_series(level_quote: pd.DataFrame, a: str, b: str, op: str) -> pd.Series:
    """A/B or A−B on market quotes; spreads of %-quoted series are returned in bps."""
    x, y = level_quote[a], level_quote[b]
    if op == "ratio":
        return (x / y).dropna()
    bps = change_kind(BY_ID[a]) == "bps" and change_kind(BY_ID[b]) == "bps"
    return ((x - y) * (100 if bps else 1)).dropna()


def daily_changes(level_raw: pd.DataFrame) -> pd.DataFrame:
    """Log returns (%) for prices, bps/pts changes otherwise; level_raw must NOT be carried forward."""
    out = {}
    for aid in level_raw.columns:
        s = level_raw[aid]
        kind = change_kind(BY_ID[aid])
        out[aid] = np.log(s).diff() * 100 if kind == "pct" else s.diff() * (100 if kind == "bps" else 1)
    return pd.DataFrame(out)
