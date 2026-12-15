"""
Live (intraday) DI1 curve — B3 delayed quotes, never stored
============================================================

SOURCE
------
B3's public delayed quote feed (~15 minutes behind), read through PYield's
intraday fetcher.  Nothing here touches Supabase: the snapshot lives in the
app's memory and is replaced each time the user clicks "update".

RATE PER CONTRACT (first available)
-----------------------------------
manual       rate typed by the user (overrides everything)
trade        last traded rate, if the contract traded today
mid          midpoint of best bid and ask
prev_settle  previous settlement rate
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from data_pipeline.di_curve import build_curve_vertices

BRT = ZoneInfo("America/Sao_Paulo")
QUOTE_DELAY = timedelta(minutes=15)
MARKET_OPEN = time(9, 16)   # first delayed quotes of the day


def fetch_live_quotes() -> tuple[pd.DataFrame, date | None, datetime]:
    """Returns (quotes, trade_date, fetched_at). Empty quotes if B3 has nothing yet."""
    from pyield import bday
    from pyield.b3.futures.intraday import fetch_intraday_df

    fetched_at = datetime.now(BRT)
    if bday.is_business_day(fetched_at.date()) and fetched_at.time() < MARKET_OPEN:
        return pd.DataFrame(), None, fetched_at

    pl = fetch_intraday_df("DI1")
    if pl.is_empty():
        return pd.DataFrame(), None, fetched_at
    df = pl.to_pandas()

    traded = df["LastRate"].notna() & (df["TradeVolume"].fillna(0) > 0)
    mid = (df["LastBidRate"] + df["LastAskRate"]) / 2
    rate = np.select([traded, mid.notna(), df["PrevSettlementRate"].notna()],
                     [df["LastRate"], mid, df["PrevSettlementRate"]], default=np.nan)
    source = np.select([traded, mid.notna(), df["PrevSettlementRate"].notna()],
                       ["trade", "mid", "prev_settle"], default="")
    quotes = pd.DataFrame({
        "contract_code": df["TickerSymbol"],
        "expiry_date": pd.to_datetime(df["ExpirationDate"]).dt.date.astype(str),
        "du": df["BDaysToExp"].astype(int),
        "b3_rate": rate,
        "b3_source": source,
        "last_rate": df["LastRate"],
        "bid_rate": df["LastBidRate"],
        "ask_rate": df["LastAskRate"],
        "prev_settle": df["PrevSettlementRate"],
        "volume": df["TradeVolume"],
    }).dropna(subset=["b3_rate"]).sort_values("du").reset_index(drop=True)
    trade_date = pd.Timestamp(df["TradeDate"].iloc[0]).date()
    return quotes, trade_date, fetched_at


def build_live_curve(quotes: pd.DataFrame, trade_date: date, overrides: dict[str, float]) -> pd.DataFrame:
    """Curve vertices (rate_252, forward_rate) from B3 quotes plus manual overrides (decimal rates)."""
    q = quotes.copy()
    manual = q["contract_code"].map(overrides)
    q["settlement_rate"] = manual.fillna(q["b3_rate"])
    q["source"] = np.where(manual.notna(), "manual", q["b3_source"])
    q["ref_date"] = trade_date.isoformat()
    curve = build_curve_vertices(q, trade_date)
    return curve.merge(q[["contract_code", "source", "b3_rate", "b3_source"]], on="contract_code")


def quote_time(fetched_at: datetime) -> datetime:
    return fetched_at - QUOTE_DELAY
