"""
IBC-Br — BCB monthly economic activity index, total and by sector
==================================================================

SOURCE
------
BCB SGS, index levels (2002=100), each sector with and without seasonal
adjustment.  Raw values go to `bcb_series` (append-only, data_pipeline/sgs.py);
BCB re-estimates the SA series every month, so revisions are kept as history.

DEFINITIONS
-----------
mom            % change of the SA index
mm3m           3-month moving average of the SA index
yoy            % change over 12 months (SA index by default, as in the reference
               report; the NSA index is the more common convention)
carry_year     average of the current year with the remaining months held at the
               last value, vs the previous year's average
carry_quarter  same for the current quarter vs the previous quarter
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from data_pipeline.sgs import fetch_sgs, load_latest, save_series


@dataclass(frozen=True)
class Sector:
    key: str
    label: str
    nsa_code: int
    sa_code: int
    weight: float | None   # approximate analytical weight (reference report), not official


SECTORS: list[Sector] = [
    Sector("total", "Total", 24363, 24364, 100.0),
    Sector("agro", "Agropecuária", 29601, 29602, 6.6),
    Sector("industria", "Indústria", 29603, 29604, 33.4),
    Sector("servicos", "Serviços", 29605, 29606, 46.7),
    Sector("impostos", "Impostos", 29609, 29610, 13.6),
    Sector("ex_agro", "Total Ex-Agropecuária", 29607, 29608, 93.7),
]
BY_KEY = {s.key: s for s in SECTORS}
_CODE_TO_COL = {**{s.nsa_code: s.key for s in SECTORS}, **{s.sa_code: f"{s.key}_sa" for s in SECTORS}}


def update_ibcbr_data(progress=None) -> pd.DataFrame:
    out, codes = [], list(_CODE_TO_COL)
    for i, code in enumerate(codes):
        if progress:
            progress(i, len(codes), _CODE_TO_COL[code])
        try:
            df = fetch_sgs(code)
            added = save_series(code, df)
            out.append({"series": _CODE_TO_COL[code], "code": code, "last_month": df["ref_date"].max(),
                        "rows_added": added, "error": ""})
        except Exception as e:
            out.append({"series": _CODE_TO_COL[code], "code": code, "last_month": None,
                        "rows_added": 0, "error": f"{type(e).__name__}: {e}"})
    return pd.DataFrame(out)


def load_ibcbr() -> pd.DataFrame:
    """Wide: index = month; columns `total`, `total_sa`, `agro`, `agro_sa`, ..."""
    return to_wide(load_latest(list(_CODE_TO_COL)))


def to_wide(long: pd.DataFrame) -> pd.DataFrame:
    if long.empty:
        return pd.DataFrame()
    if "collected_at" in long:
        long = long.sort_values("collected_at")
    long = long.drop_duplicates(["series_code", "ref_date"], keep="last").assign(
        col=lambda d: d["series_code"].map(_CODE_TO_COL),
        ref_date=lambda d: pd.to_datetime(d["ref_date"]),
        value=lambda d: pd.to_numeric(d["value"]),
    )
    return long.pivot(index="ref_date", columns="col", values="value").sort_index()


# ---------------------------------------------------------------------------
# Transformations
# ---------------------------------------------------------------------------

def mom(s: pd.Series) -> pd.Series:
    return s.pct_change(fill_method=None) * 100


def mm3m(s: pd.Series) -> pd.Series:
    return s.rolling(3).mean()


def yoy(s: pd.Series) -> pd.Series:
    return (s / s.shift(12) - 1) * 100


def _hold_last(s: pd.Series, until: pd.Timestamp) -> pd.Series:
    t = s.index[-1]
    fill = pd.date_range(t + pd.offsets.MonthBegin(1), until, freq="MS")
    return pd.concat([s, pd.Series(s.iloc[-1], index=fill)])


def carry_year(s: pd.Series) -> float:
    s = s.dropna()
    t = s.index[-1]
    cur = _hold_last(s[s.index.year == t.year], pd.Timestamp(t.year, 12, 1))
    return (cur.mean() / s[s.index.year == t.year - 1].mean() - 1) * 100


def carry_quarter(s: pd.Series) -> float:
    s = s.dropna()
    t = s.index[-1]
    q_start = pd.Timestamp(t.year, 3 * ((t.month - 1) // 3) + 1, 1)
    cur = _hold_last(s.loc[q_start:], q_start + pd.offsets.MonthBegin(2))
    prev = s.loc[q_start - pd.offsets.MonthBegin(3): q_start - pd.offsets.MonthBegin(1)]
    return (cur.mean() / prev.mean() - 1) * 100


def rebase(s: pd.Series, base: str = "2011-01-01") -> pd.Series:
    return s / s.loc[base] * 100
