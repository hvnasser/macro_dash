"""
Portfolio backtest — weights in, NAV and risk metrics out
=========================================================

Inputs: a panel of daily total-return prices (ETFs dividend-adjusted, FX as
USD vs currency) and weights (+ long, − short, as a fraction of NAV).

Mechanics
---------
* Positions are worth w·NAV right after each rebalance and then drift with
  their own returns; daily P&L = Σ position·return. The part of NAV not
  invested (1 − Σw, which includes short proceeds) is cash earning 0%, so
  returns are close to excess returns and Sharpe uses rf = 0.
* Rebalancing: daily (constant weights), monthly (first business day), or
  never (buy & hold from the start).
* Only price-type assets can be held: yields, credit spreads and vol indices
  are levels, not investable returns.
* FX positions are spot only (no carry): long USDBRL = long USD vs BRL.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

ANN = 252


def backtest(prices: pd.DataFrame, weights: dict[str, float], rebalance: str = "monthly") -> pd.DataFrame:
    """Returns DataFrame: nav (starts at 100), ret, and contrib_<asset> (daily P&L in % of prior NAV)."""
    px = prices[list(weights)].dropna(how="any")
    rets = px.pct_change().iloc[1:]
    w = pd.Series(weights, dtype=float)
    nav, pos = 100.0, w * 100.0
    out_nav, out_ret, contrib = [], [], []
    prev_month = px.index[0].month
    for dt, r in rets.iterrows():
        if rebalance == "daily" or (rebalance == "monthly" and dt.month != prev_month):
            pos = w * nav
        prev_month = dt.month
        pnl = pos * r
        contrib.append(pnl / nav * 100)
        out_ret.append(pnl.sum() / nav)
        nav += pnl.sum()
        pos = pos * (1 + r)
        out_nav.append(nav)
    res = pd.DataFrame({"nav": out_nav, "ret": out_ret}, index=rets.index)
    res = pd.concat([pd.DataFrame({"nav": [100.0], "ret": [0.0]}, index=[px.index[0]]), res])
    c = pd.DataFrame(contrib, index=rets.index).add_prefix("contrib_")
    return res.join(c).fillna(0.0)


def drawdown(nav: pd.Series) -> pd.Series:
    return nav / nav.cummax() - 1


def _underwater_spells(nav: pd.Series) -> list[tuple[pd.Timestamp, pd.Timestamp, bool]]:
    """(start, end, recovered) for every period spent below a previous high."""
    dd = drawdown(nav)
    spells, start = [], None
    for dt, v in dd.items():
        if v < 0 and start is None:
            start = dt
        elif v >= 0 and start is not None:
            spells.append((start, dt, True))
            start = None
    if start is not None:
        spells.append((start, dd.index[-1], False))
    return spells


def metrics(res: pd.DataFrame, bench: pd.Series | None = None) -> dict:
    nav, r = res["nav"], res["ret"].iloc[1:]
    years = max((nav.index[-1] - nav.index[0]).days / 365.25, 1e-9)
    total = nav.iloc[-1] / nav.iloc[0] - 1
    cagr = (nav.iloc[-1] / nav.iloc[0]) ** (1 / years) - 1
    vol = r.std() * np.sqrt(ANN)
    down = r[r < 0].std() * np.sqrt(ANN)
    dd = drawdown(nav)
    trough = dd.idxmin()
    peak = nav.loc[:trough].idxmax()
    last12 = nav.loc[nav.index[-1] - pd.DateOffset(years=1):]
    dd12 = drawdown(last12)
    spells = _underwater_spells(nav)
    longest = max(spells, key=lambda s: (s[1] - s[0]).days, default=None)
    cur = spells[-1] if spells and not spells[-1][2] else None
    monthly = nav.resample("ME").last().pct_change().dropna()
    var95 = -np.percentile(r, 5)
    m = {
        "Start": nav.index[0].date(), "End": nav.index[-1].date(),
        "Total return": total, "Annualized return (CAGR)": cagr,
        "1Y return": last12.iloc[-1] / last12.iloc[0] - 1 if len(last12) > 1 else np.nan,
        "Annualized volatility": vol,
        "Sharpe (rf = 0)": (r.mean() * ANN) / vol if vol else np.nan,
        "Sortino (rf = 0)": (r.mean() * ANN) / down if down else np.nan,
        "Max drawdown": dd.min(),
        "Max drawdown period": f"{peak:%d/%m/%Y} → {trough:%d/%m/%Y}",
        "Max drawdown, last 12M": dd12.min(),
        "Current drawdown": dd.iloc[-1],
        "Calmar (CAGR / |max DD|)": cagr / abs(dd.min()) if dd.min() < 0 else np.nan,
        "Longest time under water (days)": (longest[1] - longest[0]).days if longest else 0,
        "Longest under-water period": (f"{longest[0]:%d/%m/%Y} → {longest[1]:%d/%m/%Y}"
                                       + ("" if longest[2] else " (not recovered)")) if longest else "–",
        "Current time under water (days)": (cur[1] - cur[0]).days if cur else 0,
        "Time spent under water": float((dd < 0).mean()),
        "Best day": r.max(), "Worst day": r.min(),
        "Best month": monthly.max() if len(monthly) else np.nan,
        "Worst month": monthly.min() if len(monthly) else np.nan,
        "Positive months": float((monthly > 0).mean()) if len(monthly) else np.nan,
        "Daily VaR 95% (historical)": var95,
        "Daily CVaR 95%": -r[r <= -var95].mean(),
        "Skew (daily)": r.skew(), "Excess kurtosis (daily)": r.kurt(),
    }
    if bench is not None:
        b = bench.reindex(r.index).dropna()
        rr = r.reindex(b.index)
        if len(b) > 20 and b.std() > 0:
            beta = rr.cov(b) / b.var()
            m["Beta vs benchmark"] = beta
            m["Correlation vs benchmark"] = rr.corr(b)
            active = rr - b
            m["Tracking error"] = active.std() * np.sqrt(ANN)
            m["Information ratio"] = active.mean() * ANN / (active.std() * np.sqrt(ANN)) if active.std() else np.nan
    return m


PCT_KEYS = {"Total return", "Annualized return (CAGR)", "1Y return", "Annualized volatility", "Max drawdown",
            "Max drawdown, last 12M", "Current drawdown", "Time spent under water", "Best day", "Worst day",
            "Best month", "Worst month", "Positive months", "Daily VaR 95% (historical)", "Daily CVaR 95%",
            "Tracking error"}


def fmt_metric(key: str, v) -> str:
    if isinstance(v, str):
        return v
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return "–"
    if hasattr(v, "strftime"):
        return f"{v:%d/%m/%Y}"
    if key in PCT_KEYS:
        return f"{v * 100:+.2f}%" if key not in {"Annualized volatility", "Time spent under water",
                                                 "Positive months", "Tracking error",
                                                 "Daily VaR 95% (historical)", "Daily CVaR 95%"} else f"{v * 100:.1f}%"
    if "days" in key:
        return f"{int(v):,}"
    return f"{v:.2f}"


def monthly_table(nav: pd.Series) -> pd.DataFrame:
    """Year × month returns (%), plus the full-year return."""
    m = nav.resample("ME").last()
    first = nav.iloc[:1]
    m = pd.concat([first, m])
    m = m[~m.index.duplicated(keep="last")].pct_change().dropna() * 100
    t = m.to_frame("r").assign(y=m.index.year, mo=m.index.strftime("%b"))
    tab = t.pivot(index="y", columns="mo", values="r")
    tab = tab.reindex(columns=["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"])
    yearly = nav.groupby(nav.index.year).last()
    start = nav.groupby(nav.index.year).first().iloc[:1]
    base = pd.concat([start, yearly]).shift(1).iloc[1:]
    base.index = yearly.index
    tab["Year"] = (yearly / base - 1) * 100
    tab.index.name = None
    return tab.sort_index(ascending=False)


FACTORS = {   # name: (asset_id, "pct" return | "pts" point change)
    "S&P 500": ("EQ_US_SPX", "pct"),
    "Oil (Brent)": ("CM_BRENT", "pct"),
    "Gold": ("CM_GOLD", "pct"),
    "Long Treasuries (TLT)": ("RT_US_TLT", "pct"),
    "Dollar index (DXY)": ("FX_US_DXY", "pct"),
    "VIX": ("OT_US_VIX", "pts"),
}


def factor_exposures(ret: pd.Series, levels: pd.DataFrame, min_obs: int = 60) -> pd.DataFrame:
    """Beta and correlation of daily portfolio returns vs each factor, full period and last 12M.

    Price factors use daily % returns (beta = portfolio % per 1% factor move); VIX uses daily
    point changes (beta = portfolio % per 1 VIX point). Days the factor did not trade are skipped.
    """
    r = ret.iloc[1:] * 100
    rows = []
    for name, (aid, kind) in FACTORS.items():
        if aid not in levels:
            rows.append({"Factor": name})
            continue
        lv = levels[aid]
        f = (lv.pct_change() * 100 if kind == "pct" else lv.diff())
        f = f[lv.diff() != 0]                       # holidays / carried-forward days
        row = {"Factor": name, "Beta unit": "% per 1%" if kind == "pct" else "% per 1 VIX pt"}
        for tag, start in (("", r.index[0]), (" 12M", r.index[-1] - pd.DateOffset(years=1))):
            d = pd.concat([r.loc[start:], f.loc[start:]], axis=1, join="inner").dropna()
            if len(d) >= min_obs and d.iloc[:, 1].var() > 0:
                row[f"Beta{tag}"] = d.iloc[:, 0].cov(d.iloc[:, 1]) / d.iloc[:, 1].var()
                row[f"Correlation{tag}"] = d.iloc[:, 0].corr(d.iloc[:, 1])
        rows.append(row)
    cols = ["Factor", "Beta", "Correlation", "Beta 12M", "Correlation 12M", "Beta unit"]
    return pd.DataFrame(rows).reindex(columns=cols)
