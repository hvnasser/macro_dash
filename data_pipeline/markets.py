"""
Macro securities & assets — catalog, daily prices, quality checks
=================================================================

SOURCES (free)
--------------
yahoo   Yahoo Finance via yfinance (indices, ETFs, FX, futures, crypto, vol)
fred    FRED CSV (US Treasury 2Y/10Y; ICE BofA OAS spreads — FRED keeps only
        ~3 years of history for the ICE series)
di      Brazil 2Y/10Y, interpolated (flat-forward) from our own di_curve_vertices

STORAGE
-------
market_assets  catalog (this file is the source of truth; synced on each update)
market_prices  one row per (asset_id, ref_date): close (+ adj_close for Yahoo).
               FRED/DI: first value wins. Yahoo revises recent closes (FX for hours
               after the London-midnight snapshot), so its last LOOKBACK_DAYS are
               overwritten on every run. Older history is frozen, except when Yahoo
               restates it (split or dividend): then the asset's whole history is
               re-downloaded, see `restated`.

MISSING PRICES
--------------
1. Only real observations are stored; a holiday or gap is simply no row.
2. A day is stored only after that market's close (in BRT), so Yahoo's live
   intraday price is never frozen as a close. Future-dated rows are skipped.
3. Gaps are handled when reading: `price_panel` puts everything on a Mon–Fri
   calendar and carries the last price forward for up to FILL_LIMIT days
   (holidays → 0% change); older gaps stay NaN and count as stale.
4. Yahoo FX ("XXX=X") daily bars are dated one day late since Aug-2010; the value for
   day D is the next bar's open (London midnight ≈ 21:00 BRT), see FX_REDATE_FROM.
5. FX one-day spikes that fully revert (Yahoo bad prints, e.g. USDCOP 3379 → 33.4)
   are removed (`spike_dates`, 3.5σ). Other classes are not auto-cleaned: there a
   reverting 5σ day is usually real (March 2020).
6. `quality_report` flags stale assets and suspicious one-day jumps for review.
"""

from __future__ import annotations

import io
import math
import time as _time
from dataclasses import asdict, dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import requests

from data_pipeline.stocks import (RETIRED_IDS, STOCK_LIST, STOCK_PREFIX, USER_MARK, TickerError, lookup,
                                  normalize_ticker, stock_id)
from utils.db import _clean_records, get_client

BRT = ZoneInfo("America/Sao_Paulo")
HISTORY_START = date(2005, 1, 1)
LOOKBACK_DAYS = 10
FILL_LIMIT = 5

# Market close in BRT after which a day's price is final enough to store.
CLOSE_BRT = {"Asia-Pacific": time(7, 0), "Europe": time(14, 30), "Americas": time(18, 30),
             "Middle East & Africa": time(14, 30), "FX": time(21, 0), "Crypto": time(21, 30),
             "Global": time(19, 30)}


@dataclass(frozen=True)
class Asset:
    asset_id: str
    name: str
    asset_class: str       # FX / Commodity / Rates / Equity / Credit / Others
    subclass: str
    country: str           # ISO-2, EU, Global, EM
    region: str            # Americas / Europe / Asia-Pacific / Middle East & Africa / Global
    unit: str
    source: str            # yahoo / fred / di
    ticker: str
    quote: str = ""

    @property
    def is_stock(self) -> bool:
        return self.subclass.startswith(STOCK_PREFIX)

    @property
    def display_class(self) -> str:
        """Class shown in the app: single stocks apart from indices and ETFs."""
        return "Stocks" if self.is_stock else self.asset_class

    @property
    def close_brt(self) -> time:
        if self.subclass in ("G10", "EM", "Dollar index"):
            return CLOSE_BRT["FX"]
        if self.subclass == "Crypto":
            return CLOSE_BRT["Crypto"]
        return CLOSE_BRT.get(self.region, CLOSE_BRT["Global"])


def _eq(aid, name, country, region, ticker, sub="Index", unit="index"):
    return Asset(aid, name, "Equity", sub, country, region, unit, "yahoo", ticker)


def _etf(aid, name, ticker, sub, country="US", region="Americas"):
    return Asset(aid, name, "Equity", sub, country, region, "USD", "yahoo", ticker)


def _fx(aid, name, country, region, ticker, sub, quote):
    return Asset(aid, name, "FX", sub, country, region, "rate", "yahoo", ticker, quote)


def _cmd(aid, name, ticker, sub, unit):
    return Asset(aid, name, "Commodity", sub, "Global", "Global", unit, "yahoo", ticker)


def _stock(ticker, name, sector, country, region, currency, quote=""):
    return Asset(stock_id(ticker), f"{name} ({ticker.removesuffix('.SA')})", "Equity", STOCK_PREFIX + sector,
                 country, region, currency, "yahoo", ticker, quote)


CATALOG: list[Asset] = [
    # --- Equity: indices -------------------------------------------------
    _eq("EQ_US_SPX", "S&P 500", "US", "Americas", "^GSPC"),
    _eq("EQ_US_NDX", "Nasdaq 100", "US", "Americas", "^NDX"),
    _eq("EQ_US_DJI", "Dow Jones", "US", "Americas", "^DJI"),
    _eq("EQ_US_RUT", "Russell 2000", "US", "Americas", "^RUT"),
    _eq("EQ_BR_IBOV", "Ibovespa", "BR", "Americas", "^BVSP"),
    _eq("EQ_BR_SMLL", "Brazil Small Caps (SMAL11)", "BR", "Americas", "SMAL11.SA", unit="BRL"),
    _eq("EQ_MX_IPC", "Mexico IPC", "MX", "Americas", "^MXX"),
    _eq("EQ_CL_MSCI", "Chile (ECH ETF)", "CL", "Americas", "ECH", sub="Country ETF", unit="USD"),
    _eq("EQ_AR_MSCI", "Argentina (ARGT ETF)", "AR", "Americas", "ARGT", sub="Country ETF", unit="USD"),
    _eq("EQ_EU_SX5E", "Euro Stoxx 50", "EU", "Europe", "^STOXX50E"),
    _eq("EQ_DE_DAX", "DAX", "DE", "Europe", "^GDAXI"),
    _eq("EQ_FR_CAC", "CAC 40", "FR", "Europe", "^FCHI"),
    _eq("EQ_GB_UKX", "FTSE 100", "GB", "Europe", "^FTSE"),
    _eq("EQ_IT_MIB", "FTSE MIB", "IT", "Europe", "FTSEMIB.MI"),
    _eq("EQ_ES_IBEX", "IBEX 35", "ES", "Europe", "^IBEX"),
    _eq("EQ_JP_NKY", "Nikkei 225", "JP", "Asia-Pacific", "^N225"),
    _eq("EQ_JP_TPX", "TOPIX (1306 ETF)", "JP", "Asia-Pacific", "1306.T", sub="Country ETF", unit="JPY"),
    _eq("EQ_HK_HSI", "Hang Seng", "HK", "Asia-Pacific", "^HSI"),
    # Yahoo has no history for 000300.SS → use the USD-listed CSI 300 ETF
    _eq("EQ_CN_CSI300", "China CSI 300 (ASHR ETF)", "CN", "Asia-Pacific", "ASHR", sub="Country ETF", unit="USD"),
    _eq("EQ_CN_SHCOMP", "Shanghai Composite", "CN", "Asia-Pacific", "000001.SS"),
    _eq("EQ_KR_KOSPI", "KOSPI", "KR", "Asia-Pacific", "^KS11"),
    _eq("EQ_TW_TAIEX", "Taiwan TAIEX", "TW", "Asia-Pacific", "^TWII"),
    _eq("EQ_IN_NIFTY", "Nifty 50", "IN", "Asia-Pacific", "^NSEI"),
    _eq("EQ_AU_ASX", "ASX 200", "AU", "Asia-Pacific", "^AXJO"),
    _eq("EQ_GL_ACWI", "MSCI ACWI (ACWI ETF)", "Global", "Global", "ACWI", sub="Global ETF", unit="USD"),
    _eq("EQ_EM_EEM", "MSCI EM (EEM ETF)", "EM", "Global", "EEM", sub="Global ETF", unit="USD"),
    # --- Equity: US sector ETFs -------------------------------------------
    _etf("EQ_US_XLK", "Technology (XLK)", "XLK", "Sector ETF"),
    _etf("EQ_US_XLF", "Financials (XLF)", "XLF", "Sector ETF"),
    _etf("EQ_US_XLE", "Energy (XLE)", "XLE", "Sector ETF"),
    _etf("EQ_US_XLV", "Health Care (XLV)", "XLV", "Sector ETF"),
    _etf("EQ_US_XLY", "Consumer Discretionary (XLY)", "XLY", "Sector ETF"),
    _etf("EQ_US_XLP", "Consumer Staples (XLP)", "XLP", "Sector ETF"),
    _etf("EQ_US_XLI", "Industrials (XLI)", "XLI", "Sector ETF"),
    _etf("EQ_US_XLB", "Materials (XLB)", "XLB", "Sector ETF"),
    _etf("EQ_US_XLU", "Utilities (XLU)", "XLU", "Sector ETF"),
    _etf("EQ_US_XLRE", "Real Estate (XLRE)", "XLRE", "Sector ETF"),
    _etf("EQ_US_XLC", "Communication Services (XLC)", "XLC", "Sector ETF"),
    _etf("EQ_US_SMH", "Semiconductors (SMH)", "SMH", "Sector ETF"),
    _etf("EQ_US_KRE", "Regional Banks (KRE)", "KRE", "Sector ETF"),
    # --- Equity: thematic ETFs --------------------------------------------
    _etf("EQ_TH_XBI", "Biotech equal-weight (XBI)", "XBI", "Thematic ETF"),
    _etf("EQ_TH_IBB", "Biotech (IBB)", "IBB", "Thematic ETF"),
    _etf("EQ_TH_SOXX", "Semiconductors (SOXX)", "SOXX", "Thematic ETF"),
    _etf("EQ_TH_IGV", "Software (IGV)", "IGV", "Thematic ETF"),
    _etf("EQ_TH_CIBR", "Cybersecurity (CIBR)", "CIBR", "Thematic ETF"),
    _etf("EQ_TH_AIQ", "AI & Big Data (AIQ)", "AIQ", "Thematic ETF"),
    _etf("EQ_TH_BOTZ", "Robotics & AI (BOTZ)", "BOTZ", "Thematic ETF"),
    _etf("EQ_TH_SRVR", "Data Centers & Infra (SRVR)", "SRVR", "Thematic ETF"),
    _etf("EQ_TH_GRID", "Smart Grid Infra (GRID)", "GRID", "Thematic ETF"),
    _etf("EQ_TH_PAVE", "US Infrastructure (PAVE)", "PAVE", "Thematic ETF"),
    _etf("EQ_TH_URA", "Uranium (URA)", "URA", "Thematic ETF"),
    _etf("EQ_TH_NLR", "Nuclear Energy (NLR)", "NLR", "Thematic ETF"),
    _etf("EQ_TH_TAN", "Solar (TAN)", "TAN", "Thematic ETF"),
    _etf("EQ_TH_ICLN", "Clean Energy (ICLN)", "ICLN", "Thematic ETF"),
    _etf("EQ_TH_LIT", "Lithium & Battery (LIT)", "LIT", "Thematic ETF"),
    _etf("EQ_TH_ITA", "Aerospace & Defense (ITA)", "ITA", "Thematic ETF"),
    _etf("EQ_TH_ARKK", "Disruptive Innovation (ARKK)", "ARKK", "Thematic ETF"),
    _etf("EQ_TH_XHB", "Homebuilders (XHB)", "XHB", "Thematic ETF"),
    _etf("EQ_TH_QTUM", "Quantum Computing (QTUM)", "QTUM", "Thematic ETF"),
    # --- Equity: strategy ETFs (factors, style, risk parity, trend, tail, income)
    _etf("EQ_ST_MTUM", "Momentum factor (MTUM)", "MTUM", "Strategy ETF"),
    _etf("EQ_ST_QUAL", "Quality factor (QUAL)", "QUAL", "Strategy ETF"),
    _etf("EQ_ST_VLUE", "Value factor (VLUE)", "VLUE", "Strategy ETF"),
    _etf("EQ_ST_USMV", "Min volatility (USMV)", "USMV", "Strategy ETF"),
    _etf("EQ_ST_SPHB", "High beta (SPHB)", "SPHB", "Strategy ETF"),
    _etf("EQ_ST_RSP", "S&P 500 equal-weight (RSP)", "RSP", "Strategy ETF"),
    _etf("EQ_ST_IWF", "Russell 1000 Growth (IWF)", "IWF", "Strategy ETF"),
    _etf("EQ_ST_IWD", "Russell 1000 Value (IWD)", "IWD", "Strategy ETF"),
    _etf("EQ_ST_RPAR", "Risk parity (RPAR)", "RPAR", "Strategy ETF", country="Global", region="Global"),
    _etf("EQ_ST_ALLW", "All Weather (ALLW)", "ALLW", "Strategy ETF", country="Global", region="Global"),
    _etf("EQ_ST_DBMF", "Managed futures (DBMF)", "DBMF", "Strategy ETF", country="Global", region="Global"),
    _etf("EQ_ST_KMLM", "Managed futures (KMLM)", "KMLM", "Strategy ETF", country="Global", region="Global"),
    _etf("EQ_ST_CTA", "Managed futures (CTA)", "CTA", "Strategy ETF", country="Global", region="Global"),
    _etf("EQ_ST_TAIL", "Tail-risk hedge (TAIL)", "TAIL", "Strategy ETF"),
    _etf("EQ_ST_SVOL", "Short volatility (SVOL)", "SVOL", "Strategy ETF"),
    _etf("EQ_ST_JEPI", "Equity premium income (JEPI)", "JEPI", "Strategy ETF"),
    _etf("EQ_ST_SCHD", "Dividend equity (SCHD)", "SCHD", "Strategy ETF"),
    # --- FX (Yahoo convention: XXX=X is USD/XXX) ---------------------------
    _fx("FX_US_DXY", "Dollar Index (DXY)", "US", "Americas", "DX-Y.NYB", "Dollar index", "index"),
    _fx("FX_EU_EURUSD", "EURUSD", "EU", "Europe", "EURUSD=X", "G10", "USD per EUR"),
    _fx("FX_JP_USDJPY", "USDJPY", "JP", "Asia-Pacific", "JPY=X", "G10", "JPY per USD"),
    _fx("FX_GB_GBPUSD", "GBPUSD", "GB", "Europe", "GBPUSD=X", "G10", "USD per GBP"),
    _fx("FX_AU_AUDUSD", "AUDUSD", "AU", "Asia-Pacific", "AUDUSD=X", "G10", "USD per AUD"),
    _fx("FX_CA_USDCAD", "USDCAD", "CA", "Americas", "CAD=X", "G10", "CAD per USD"),
    _fx("FX_CH_USDCHF", "USDCHF", "CH", "Europe", "CHF=X", "G10", "CHF per USD"),
    _fx("FX_NZ_NZDUSD", "NZDUSD", "NZ", "Asia-Pacific", "NZDUSD=X", "G10", "USD per NZD"),
    _fx("FX_BR_USDBRL", "USDBRL", "BR", "Americas", "BRL=X", "EM", "BRL per USD"),
    _fx("FX_MX_USDMXN", "USDMXN", "MX", "Americas", "MXN=X", "EM", "MXN per USD"),
    _fx("FX_CL_USDCLP", "USDCLP", "CL", "Americas", "CLP=X", "EM", "CLP per USD"),
    _fx("FX_CO_USDCOP", "USDCOP", "CO", "Americas", "COP=X", "EM", "COP per USD"),
    # Yahoo has no history for offshore CNH → onshore CNY
    _fx("FX_CN_USDCNY", "USDCNY", "CN", "Asia-Pacific", "CNY=X", "EM", "CNY per USD"),
    _fx("FX_ZA_USDZAR", "USDZAR", "ZA", "Middle East & Africa", "ZAR=X", "EM", "ZAR per USD"),
    _fx("FX_IN_USDINR", "USDINR", "IN", "Asia-Pacific", "INR=X", "EM", "INR per USD"),
    _fx("FX_KR_USDKRW", "USDKRW", "KR", "Asia-Pacific", "KRW=X", "EM", "KRW per USD"),
    _fx("FX_TR_USDTRY", "USDTRY", "TR", "Middle East & Africa", "TRY=X", "EM", "TRY per USD"),
    _fx("FX_IL_USDILS", "USDILS", "IL", "Middle East & Africa", "ILS=X", "EM", "ILS per USD"),
    # --- Commodities (front-month futures) ---------------------------------
    _cmd("CM_BRENT", "Brent", "BZ=F", "Energy", "USD/bbl"),
    _cmd("CM_WTI", "WTI", "CL=F", "Energy", "USD/bbl"),
    _cmd("CM_NATGAS", "Natural Gas (Henry Hub)", "NG=F", "Energy", "USD/MMBtu"),
    _cmd("CM_GOLD", "Gold", "GC=F", "Metals", "USD/oz"),
    _cmd("CM_SILVER", "Silver", "SI=F", "Metals", "USD/oz"),
    _cmd("CM_COPPER", "Copper", "HG=F", "Metals", "USD/lb"),
    _cmd("CM_IRONORE", "Iron Ore 62% (SGX/COMEX)", "TIO=F", "Metals", "USD/t"),
    _cmd("CM_SOY", "Soybeans", "ZS=F", "Agriculture", "USc/bu"),
    _cmd("CM_CORN", "Corn", "ZC=F", "Agriculture", "USc/bu"),
    _cmd("CM_WHEAT", "Wheat", "ZW=F", "Agriculture", "USc/bu"),
    _cmd("CM_SUGAR", "Sugar #11", "SB=F", "Agriculture", "USc/lb"),
    _cmd("CM_COFFEE", "Coffee (Arabica)", "KC=F", "Agriculture", "USc/lb"),
    _cmd("CM_CATTLE", "Live Cattle", "LE=F", "Agriculture", "USc/lb"),
    _cmd("CM_DBC", "Broad Commodities (DBC ETF)", "DBC", "Index", "USD"),
    # --- Rates -------------------------------------------------------------
    Asset("RT_US_2Y", "US Treasury 2Y", "Rates", "Govt 2Y", "US", "Americas", "%", "fred", "DGS2"),
    Asset("RT_US_10Y", "US Treasury 10Y", "Rates", "Govt 10Y", "US", "Americas", "%", "fred", "DGS10"),
    Asset("RT_BR_2Y", "Brazil DI 2Y", "Rates", "Govt 2Y", "BR", "Americas", "%", "di", "504"),
    Asset("RT_BR_10Y", "Brazil DI 10Y", "Rates", "Govt 10Y", "BR", "Americas", "%", "di", "2520"),
    Asset("RT_US_SHY", "US Treasury 1-3Y (SHY)", "Rates", "Treasury ETF", "US", "Americas", "USD", "yahoo", "SHY"),
    Asset("RT_US_IEF", "US Treasury 7-10Y (IEF)", "Rates", "Treasury ETF", "US", "Americas", "USD", "yahoo", "IEF"),
    Asset("RT_US_TLT", "US Treasury 20Y+ (TLT)", "Rates", "Treasury ETF", "US", "Americas", "USD", "yahoo", "TLT"),
    Asset("RT_US_TIP", "US TIPS (TIP)", "Rates", "Treasury ETF", "US", "Americas", "USD", "yahoo", "TIP"),
    # --- Credit ------------------------------------------------------------
    Asset("CR_US_IG", "US IG OAS", "Credit", "OAS", "US", "Americas", "%", "fred", "BAMLC0A0CM"),
    Asset("CR_US_BBB", "US BBB OAS", "Credit", "OAS", "US", "Americas", "%", "fred", "BAMLC0A4CBBB"),
    Asset("CR_US_HY", "US HY OAS", "Credit", "OAS", "US", "Americas", "%", "fred", "BAMLH0A0HYM2"),
    Asset("CR_US_CCC", "US CCC OAS", "Credit", "OAS", "US", "Americas", "%", "fred", "BAMLH0A3HYC"),
    Asset("CR_EU_HY", "Euro HY OAS", "Credit", "OAS", "EU", "Europe", "%", "fred", "BAMLHE00EHYIOAS"),
    Asset("CR_EM_CORP", "EM Corporate OAS", "Credit", "OAS", "EM", "Global", "%", "fred", "BAMLEMCBPIOAS"),
    Asset("CR_EM_HY", "EM HY Corporate OAS", "Credit", "OAS", "EM", "Global", "%", "fred", "BAMLEMHBHYCRPIOAS"),
    Asset("CR_US_HYG", "HY Corporate Bonds (HYG)", "Credit", "Credit ETF", "US", "Americas", "USD", "yahoo", "HYG"),
    Asset("CR_US_JNK", "HY Corporate Bonds (JNK)", "Credit", "Credit ETF", "US", "Americas", "USD", "yahoo", "JNK"),
    Asset("CR_US_LQD", "IG Corporate Bonds (LQD)", "Credit", "Credit ETF", "US", "Americas", "USD", "yahoo", "LQD"),
    Asset("CR_EM_EMB", "EM Sovereign USD Bonds (EMB)", "Credit", "Credit ETF", "EM", "Global", "USD", "yahoo", "EMB"),
    # --- Others ------------------------------------------------------------
    Asset("OT_BTC", "Bitcoin", "Others", "Crypto", "Global", "Global", "USD", "yahoo", "BTC-USD"),
    Asset("OT_ETH", "Ethereum", "Others", "Crypto", "Global", "Global", "USD", "yahoo", "ETH-USD"),
    Asset("OT_US_VIX", "VIX", "Others", "Volatility", "US", "Americas", "index", "yahoo", "^VIX"),
    Asset("OT_US_VVIX", "VVIX", "Others", "Volatility", "US", "Americas", "index", "yahoo", "^VVIX"),
    Asset("OT_US_MOVE", "MOVE (bond vol)", "Others", "Volatility", "US", "Americas", "index", "yahoo", "^MOVE"),
    # --- Stocks --------------------------------------------------------------
    *[_stock(*row) for row in STOCK_LIST],
]
CATALOG_IDS = {a.asset_id for a in CATALOG}

# Built-in catalog + tickers added by the user. Changed in place by set_user_assets,
# so modules that imported these names always see the current catalog.
ASSETS: list[Asset] = list(CATALOG)
BY_ID = {a.asset_id: a for a in ASSETS}


# ---------------------------------------------------------------------------
# Catalog
# ---------------------------------------------------------------------------

def _asset_row(a: Asset) -> dict:
    r = asdict(a)
    r["source_ticker"] = r.pop("ticker")
    r["close_brt"] = a.close_brt.strftime("%H:%M")
    return r


def fetch_user_assets() -> list[dict]:
    """Rows of `market_assets` added from the Stocks page (not in the built-in catalog)."""
    rows = (get_client().table("market_assets")
            .select("asset_id, name, asset_class, subclass, country, region, unit, quote, source, source_ticker")
            .like("asset_id", "ST%").execute().data)
    return [r for r in rows if r["asset_id"] not in CATALOG_IDS and (r["subclass"] or "").startswith(STOCK_PREFIX)
            and (r["asset_id"] not in RETIRED_IDS or r["quote"] == USER_MARK)]


def set_user_assets(rows: list[dict]) -> None:
    """Merge user-added tickers into ASSETS / BY_ID (in place)."""
    user = [Asset(ticker=r["source_ticker"], quote=r["quote"] or "",
                  **{k: r[k] for k in ("asset_id", "name", "asset_class", "subclass", "country", "region",
                                       "unit", "source")})
            for r in sorted(rows, key=lambda r: r["asset_id"])]
    new = [*CATALOG, *user]
    if new == ASSETS:
        return
    BY_ID.update({a.asset_id: a for a in new})
    ids = {a.asset_id for a in new}
    for aid in [k for k in BY_ID if k not in ids]:
        BY_ID.pop(aid, None)
    ASSETS[:] = new


def add_ticker(raw: str, now: datetime | None = None) -> tuple[Asset, int]:
    """Look a ticker up on Yahoo, download its history and store both. Returns (asset, rows).
    Raises TickerError with a user-readable message when it cannot be added."""
    set_user_assets(fetch_user_assets())
    ticker = normalize_ticker(raw)
    for a in ASSETS:
        if a.source == "yahoo" and (a.ticker.upper() == ticker or a.asset_id == stock_id(ticker)):
            raise TickerError(f"{ticker} is already tracked as {a.name}.")
    i = lookup(ticker)
    a = _stock(i.ticker, i.name, i.sector, i.country, i.region, i.currency, USER_MARK)
    got = fetch_yahoo([a], {a.asset_id: HISTORY_START}).get(a.asset_id)
    df = _final_rows(a, got, now or datetime.now(BRT)) if got is not None else pd.DataFrame()
    if df.empty:
        raise TickerError(f"Yahoo has no daily price history for {ticker}.")
    get_client().table("market_assets").upsert(_asset_row(a), on_conflict="asset_id").execute()
    n = save_prices(a.asset_id, df, overwrite=True)
    set_user_assets(fetch_user_assets())
    return a, n


def remove_ticker(asset_id: str) -> None:
    """Delete a user-added ticker and its prices. Built-in assets cannot be removed."""
    if asset_id in CATALOG_IDS or not asset_id.startswith("ST_"):
        raise TickerError("Only tickers you added can be removed.")
    client = get_client()
    client.table("market_prices").delete().eq("asset_id", asset_id).execute()
    client.table("market_assets").delete().eq("asset_id", asset_id).execute()
    set_user_assets(fetch_user_assets())


def sync_catalog() -> int:
    """Write the built-in catalog to `market_assets` (metadata: overwritten on conflict)."""
    rows = [_asset_row(a) for a in CATALOG]
    get_client().table("market_assets").upsert(rows, on_conflict="asset_id").execute()
    return len(rows)


# ---------------------------------------------------------------------------
# Fetchers — each returns {asset_id: DataFrame[ref_date, close, adj_close]}
# ---------------------------------------------------------------------------

def _frame(dates, close, adj=None) -> pd.DataFrame:
    df = pd.DataFrame({"ref_date": pd.DatetimeIndex(pd.to_datetime(dates)).date, "close": close,
                       "adj_close": adj if adj is not None else np.nan})
    return df.dropna(subset=["close"])


# 3.5σ removes <1% of points for the noisiest EM pairs (CLP, COP, KRW, CNY) and ~0.05% for G10
SPIKE_SIGMA = 3.5
# Yahoo FX ("XXX=X") daily bars are dated one day late since Aug-2010: a finished bar's
# close ≈ its open = the price at the bar's start (London midnight of the previous day).
# Correlation with the dollar index (DXY, a NY future) is ~0 same-day but 0.5–0.9 when
# FX is moved back one bar. From this date the value for day D is the OPEN of the next
# bar (never provisional, even while that bar is live); before it, Yahoo's own close.
FX_REDATE_FROM = date(2010, 8, 1)
CONTEXT_DAYS = 400   # history fetched around the write window so spikes can be measured


def spike_dates(close: pd.Series, k: float = SPIKE_SIGMA) -> list:
    """Dates of one-day spikes that fully revert: |move| > k·σ on the day and on the
    next day in the opposite direction, ending within 30% of where it started.
    σ is a robust (median-absolute) daily vol over the previous year."""
    s = close[close > 0].dropna()
    r = np.log(s).diff()
    sd = (r - r.median()).abs().rolling(252, min_periods=60).median().shift(1) * 1.4826
    nxt = r.shift(-1)
    hit = ((r.abs() > k * sd) & (nxt.abs() > k * sd) & (np.sign(r) != np.sign(nxt))
           & ((r + nxt).abs() < 0.3 * r.abs()))
    return [d.date() for d in s.index[hit.fillna(False)]]


def _redate_fx(d: pd.DataFrame) -> pd.DataFrame:
    """Value for each bar's date = next bar's open (from FX_REDATE_FROM); the last bar,
    which has no next bar yet, is dropped until the next run."""
    d = d.sort_index().copy()
    nxt_open = d["Open"].shift(-1)
    late = d.index.date >= FX_REDATE_FROM
    d.loc[late, "Close"] = nxt_open[late]
    d["Adj Close"] = d["Close"]
    return d.dropna(subset=["Close"])


def _dividend_adjusted(d: pd.DataFrame) -> pd.Series:
    """Total-return close from the dividends Yahoo reports: earlier prices × Π(1 − dividend / previous close).

    Same formula as Yahoo's "Adj Close", which is wrong where the dividend and the price are in
    different units: London stocks (pounds vs pence, 100× too small) and e.g. 9988.HK (USD vs HKD).
    """
    div = d["Dividends"].fillna(0.0)
    step = (1 - div / d["Close"].shift(1)).where(div > 0, 1.0).fillna(1.0)
    return d["Close"] * step[::-1].cumprod()[::-1].shift(-1).fillna(1.0)


def fetch_yahoo(assets: list[Asset], start: dict[str, date], chunk: int = 25, attempts: int = 3) -> dict:
    """Per asset: DataFrame from start[asset] on, with df.attrs["spikes"] = FX bad prints removed
    and df.attrs["adj"] = {date: adj_close} including the CONTEXT_DAYS before start.

    Yahoo's EM FX feed has one-day spikes that revert (e.g. USDCOP 3379 → 33.4 → 3289,
    USDCLP 1012 → 988 → 1014);
    for FX those are dropped. For other classes a reverting 5σ day is usually real
    (March 2020), so they are kept and only flagged by quality_report.
    """
    import yfinance as yf

    out = {}
    for i in range(0, len(assets), chunk):
        batch = assets[i:i + chunk]
        first = min(start[a.asset_id] for a in batch) - timedelta(days=CONTEXT_DAYS)
        for k in range(attempts):
            try:
                data = yf.download([a.ticker for a in batch], start=max(first, HISTORY_START).isoformat(),
                                   progress=False, group_by="ticker", auto_adjust=False, actions=True,
                                   threads=True)
                break
            except Exception:
                if k == attempts - 1:
                    raise
                _time.sleep(5 * (k + 1))
        if not isinstance(data.columns, pd.MultiIndex):   # single ticker → flat columns
            data = pd.concat({batch[0].ticker: data}, axis=1)
        for a in batch:
            try:
                d = data[a.ticker].dropna(subset=["Close"])
            except KeyError:
                continue
            if a.ticker.endswith("=X"):
                d = _redate_fx(d)
            elif a.is_stock:
                d = d.assign(**{"Adj Close": _dividend_adjusted(d)})
            spikes = spike_dates(d["Close"]) if a.asset_class == "FX" else []
            adj = dict(zip(d.index.date, d["Adj Close"].astype(float)))
            keep = ~pd.Index(d.index.date).isin(spikes) & (d.index.date >= start[a.asset_id])
            d = d[keep]
            frame = _frame(d.index, d["Close"].values, d["Adj Close"].values)
            frame.attrs["spikes"] = [x for x in spikes if x >= start[a.asset_id]]
            frame.attrs["adj"] = adj
            out[a.asset_id] = frame
        _time.sleep(1)
    return out


_FRED_HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                                "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
                 "Accept": "text/csv,*/*"}


def _fred_csv(series_id: str, attempts: int = 5) -> str:
    # FRED throttles bursts from datacenter IPs (GitHub runners) with 403/429: retry with backoff.
    for k in range(attempts):
        r = requests.get(f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series_id}",
                         headers=_FRED_HEADERS, timeout=60)
        if r.status_code not in (403, 429, 500, 502, 503, 504):
            r.raise_for_status()
            return r.text
        if k < attempts - 1:
            _time.sleep(10 * (k + 1))
    r.raise_for_status()
    return r.text


def _fred_api(series_id: str, start: date, key: str, attempts: int = 3) -> pd.DataFrame:
    """Official FRED API (needs a free key). Missing values come as '.'."""
    params = {"series_id": series_id, "api_key": key, "file_type": "json",
              "observation_start": start.isoformat()}
    for k in range(attempts):
        try:
            r = requests.get("https://api.stlouisfed.org/fred/series/observations", params=params, timeout=60)
            r.raise_for_status()
            break
        except requests.RequestException:
            if k == attempts - 1:
                raise
            _time.sleep(5 * (k + 1))
    obs = pd.DataFrame(r.json().get("observations", []))
    if obs.empty:
        return pd.DataFrame(columns=["ref_date", "close"])
    return obs[["date", "value"]].rename(columns={"date": "ref_date", "value": "close"})


def fetch_fred(assets: list[Asset], start: dict[str, date]) -> dict:
    """Per-asset result: DataFrame, or an error string if that series failed.

    Uses the official API when FRED_API_KEY is set (required on GitHub runners:
    FRED's website download blocks datacenter IPs), else the website CSV.
    """
    import os

    key = os.environ.get("FRED_API_KEY", "").strip()
    out = {}
    for i, a in enumerate(assets):
        if i:
            _time.sleep(0.5 if key else 3)
        try:
            if key:
                df = _fred_api(a.ticker, start[a.asset_id], key)
            else:
                df = pd.read_csv(io.StringIO(_fred_csv(a.ticker)))
        except Exception as e:
            msg = str(e).replace(key, "***") if key else str(e)
            out[a.asset_id] = f"{type(e).__name__}: {msg}"
            continue
        df.columns = ["ref_date", "close"]
        df["close"] = pd.to_numeric(df["close"], errors="coerce")
        df["ref_date"] = pd.to_datetime(df["ref_date"]).dt.date
        keep = df["ref_date"] >= start[a.asset_id]
        out[a.asset_id] = _frame(df.loc[keep, "ref_date"], df.loc[keep, "close"].values)
    return out


def _flat_forward(du: np.ndarray, rates: np.ndarray, target: int) -> float:
    """DI rate at `target` business days, flat-forward between vertices (flat beyond the last)."""
    log_acc = du / 252 * np.log1p(rates)
    if target <= du[0]:
        return float(rates[0])
    if target >= du[-1]:
        fwd = (log_acc[-1] - log_acc[-2]) / (du[-1] - du[-2])
        return float(np.expm1((log_acc[-1] + fwd * (target - du[-1])) * 252 / target))
    j = int(np.searchsorted(du, target))
    w = (target - du[j - 1]) / (du[j] - du[j - 1])
    return float(np.expm1((log_acc[j - 1] + w * (log_acc[j] - log_acc[j - 1])) * 252 / target))


def fetch_di(assets: list[Asset], start: dict[str, date]) -> dict:
    first = min(start[a.asset_id] for a in assets)
    client = get_client()
    rows, off = [], 0
    while True:
        chunk = (client.table("di_curve_vertices").select("ref_date, du, rate_252")
                 .gte("ref_date", first.isoformat()).order("ref_date").range(off, off + 999).execute().data)
        rows += chunk
        if len(chunk) < 1000:
            break
        off += 1000
    df = pd.DataFrame(rows)
    out = {}
    if df.empty:
        return out
    df["du"] = df["du"].astype(int)
    df["rate_252"] = df["rate_252"].astype(float)
    for a in assets:
        target = int(a.ticker)
        vals = []
        for d, g in df.groupby("ref_date"):
            g = g.sort_values("du")
            if len(g) >= 2 and date.fromisoformat(d) >= start[a.asset_id]:
                vals.append((d, _flat_forward(g["du"].values, g["rate_252"].values, target) * 100))
        if vals:
            out[a.asset_id] = _frame([v[0] for v in vals], [v[1] for v in vals])
    return out


# ---------------------------------------------------------------------------
# Update
# ---------------------------------------------------------------------------

def _latest_dates() -> dict[str, date]:
    rows = get_client().table("market_prices_latest").select("asset_id, last_date").execute().data
    return {r["asset_id"]: date.fromisoformat(r["last_date"]) for r in rows}


def _final_rows(a: Asset, df: pd.DataFrame, now: datetime) -> pd.DataFrame:
    """Drop rows that may still be intraday: future dates, and today before the asset's close."""
    today = now.date()
    keep = df["ref_date"] < today
    if now.time() >= a.close_brt:
        keep |= df["ref_date"] == today
    return df[keep]


def save_prices(asset_id: str, df: pd.DataFrame, overwrite: bool = False, batch: int = 1000) -> int:
    """Insert prices. overwrite=False: stored values win. overwrite=True: replace them
    (used for Yahoo's refresh window, where recent closes get revised)."""
    if df.empty:
        return 0
    recs = df.assign(asset_id=asset_id, ref_date=df["ref_date"].astype(str))
    recs = _clean_records(recs[["asset_id", "ref_date", "close", "adj_close"]].to_dict(orient="records"))
    client, written = get_client(), 0
    for i in range(0, len(recs), batch):
        r = client.table("market_prices").upsert(recs[i:i + batch], on_conflict="asset_id,ref_date",
                                                 ignore_duplicates=not overwrite).execute()
        written += len(r.data or [])
    return written


def delete_prices(asset_id: str, dates: list[date]) -> None:
    for i in range(0, len(dates), 200):
        (get_client().table("market_prices").delete().eq("asset_id", asset_id)
         .in_("ref_date", [d.isoformat() for d in dates[i:i + 200]]).execute())


RESTATE_TOL = 1e-4


def _stored_anchors(today: date) -> dict[str, dict[date, float]]:
    """Stored adj_close in two reference weeks (~11 months and ~2 weeks ago), per asset."""
    out: dict[str, dict[date, float]] = {}
    for back in (340, 17):
        lo, off = today - timedelta(days=back), 0
        while True:
            rows = (get_client().table("market_prices").select("asset_id, ref_date, adj_close")
                    .gte("ref_date", lo.isoformat()).lte("ref_date", (lo + timedelta(days=6)).isoformat())
                    .order("asset_id").order("ref_date").range(off, off + 999).execute().data)
            for r in rows:
                if r["adj_close"] is not None:
                    out.setdefault(r["asset_id"], {})[date.fromisoformat(r["ref_date"])] = float(r["adj_close"])
            if len(rows) < 1000:
                break
            off += 1000
    return out


def restated(stored: dict[date, float], fresh: dict[date, float]) -> bool:
    """True when Yahoo rescaled history we already hold. After a split or dividend it rewrites
    every earlier adj_close; keeping our frozen rows would fake a price jump where old meets new."""
    def off(d):
        return abs(fresh[d] / stored[d] - 1) > RESTATE_TOL
    common = [d for d in stored if d in fresh and stored[d]]
    # a single differing day is a revised close; a rescale moves (nearly) all of an anchor week
    weeks: dict[int, list[bool]] = {}
    for d in common:
        weeks.setdefault((max(common) - d).days // 30, []).append(off(d))
    return any(sum(w) > len(w) / 2 for w in weeks.values())


def update_market_data(progress=None, now: datetime | None = None, rebuild_yahoo: bool = False) -> pd.DataFrame:
    """Sync the catalog, then download prices: the last LOOKBACK_DAYS for known assets,
    full history from HISTORY_START for new ones. Idempotent.

    Yahoo revises recent closes (FX especially), so its window is OVERWRITTEN each run
    and FX spike-and-revert prints inside it are deleted. Older history stays frozen unless
    Yahoo restated it after a split or dividend: then that asset is re-downloaded in full.
    rebuild_yahoo=True re-downloads and overwrites the whole Yahoo history (repair).
    """
    now = now or datetime.now(BRT)
    sync_catalog()
    set_user_assets(fetch_user_assets())
    latest = _latest_dates()
    start = {a.asset_id: (latest[a.asset_id] - timedelta(days=LOOKBACK_DAYS)) if a.asset_id in latest
             else HISTORY_START for a in ASSETS}
    if rebuild_yahoo:
        start.update({a.asset_id: HISTORY_START for a in ASSETS if a.source == "yahoo"})
    by_source = {s: [a for a in ASSETS if a.source == s] for s in ("yahoo", "fred", "di")}
    fetchers = {"yahoo": fetch_yahoo, "fred": fetch_fred, "di": fetch_di}

    anchors = {} if rebuild_yahoo else _stored_anchors(now.date())

    out, done, total = [], 0, len(ASSETS)
    restated_ids: set[str] = set()
    for src, assets in by_source.items():
        if progress:
            progress(done, total, f"downloading {len(assets)} assets from {src}")
        try:
            data = fetchers[src](assets, start)
            err = ""
            if src == "yahoo":
                # FX has no splits or dividends
                redo = [a for a in assets if not a.ticker.endswith("=X") and isinstance(data.get(a.asset_id), pd.DataFrame)
                        and restated(anchors.get(a.asset_id, {}), data[a.asset_id].attrs["adj"])]
                if redo:
                    if progress:
                        progress(done, total, f"re-downloading {len(redo)} histories (split/dividend)")
                    data.update(fetch_yahoo(redo, {a.asset_id: HISTORY_START for a in redo}))
                    restated_ids = {a.asset_id for a in redo}
        except Exception as e:
            data, err = {}, f"{type(e).__name__}: {e}"
        for a in assets:
            if progress:
                progress(done, total, f"saving {a.name}")
            got = data.get(a.asset_id)
            asset_err = got if isinstance(got, str) else ""
            df = _final_rows(a, got, now) if isinstance(got, pd.DataFrame) else pd.DataFrame()
            spikes = got.attrs.get("spikes", []) if isinstance(got, pd.DataFrame) else []
            try:
                added = save_prices(a.asset_id, df, overwrite=(src == "yahoo"))
                if spikes:
                    delete_prices(a.asset_id, spikes)
                e2 = err or asset_err or ("" if not df.empty or a.asset_id in latest else "no data")
            except Exception as e:
                added, e2 = 0, f"{type(e).__name__}: {e}"
            out.append({"asset_id": a.asset_id, "name": a.name, "source": src,
                        "last_date": str(df["ref_date"].max()) if not df.empty else None,
                        "rows_added": added, "spikes_removed": len(spikes),
                        "history_restated": a.asset_id in restated_ids,
                        "error": e2})
            done += 1
    return pd.DataFrame(out)


# ---------------------------------------------------------------------------
# Reading & quality
# ---------------------------------------------------------------------------

def load_prices(asset_ids: list[str] | None = None, start: date | None = None) -> pd.DataFrame:
    """Long: asset_id, ref_date (Timestamp), close, adj_close."""
    client = get_client()
    rows, off = [], 0
    while True:
        q = client.table("market_prices").select("asset_id, ref_date, close, adj_close")
        if asset_ids:
            q = q.in_("asset_id", asset_ids)
        if start:
            q = q.gte("ref_date", start.isoformat())
        chunk = q.order("asset_id").order("ref_date").range(off, off + 999).execute().data
        rows += chunk
        if len(chunk) < 1000:
            break
        off += 1000
    df = pd.DataFrame(rows)
    if not df.empty:
        df["ref_date"] = pd.to_datetime(df["ref_date"])
        df[["close", "adj_close"]] = df[["close", "adj_close"]].apply(pd.to_numeric)
    return df


def price_panel(long: pd.DataFrame, col: str = "close", fill_limit: int = FILL_LIMIT) -> pd.DataFrame:
    """Wide Mon–Fri panel; last price carried forward up to `fill_limit` days."""
    wide = long.pivot(index="ref_date", columns="asset_id", values=col).sort_index()
    bdays = pd.bdate_range(wide.index.min(), wide.index.max())
    return wide.reindex(bdays).ffill(limit=fill_limit)


def quality_report(long: pd.DataFrame, now: datetime | None = None, stale_bdays: int = 3,
                   jump_sigma: float = 8.0) -> pd.DataFrame:
    """One row per flagged asset: stale (no new price for > stale_bdays weekdays) or a
    suspicious jump (latest 1-day move > jump_sigma × its 1-year daily std)."""
    now = now or datetime.now(BRT)
    ref = pd.Timestamp(now.date())
    flags = []
    for aid, g in long.sort_values("ref_date").groupby("asset_id"):
        a = BY_ID.get(aid)
        if a is None:
            continue
        last = g["ref_date"].iloc[-1]
        lag = len(pd.bdate_range(last, ref)) - 1
        expected = 1 if now.time() < a.close_brt else 0
        if a.source == "fred":
            expected += 1   # FRED posts with a one-day lag
        if lag - expected > stale_bdays:
            flags.append({"asset_id": aid, "name": a.name, "issue": "stale", "last_date": last.date(),
                          "detail": f"no new price for {lag} weekdays"})
        s = g.set_index("ref_date")["close"]
        if (s > 0).all() and len(s) > 60:
            r = np.log(s).diff().dropna()
            sd = r.iloc[-253:-1].std()
            if sd and abs(r.iloc[-1]) > jump_sigma * sd:
                flags.append({"asset_id": aid, "name": a.name, "issue": "jump", "last_date": last.date(),
                              "detail": f"{math.expm1(r.iloc[-1]) * 100:+.1f}% in one day ({abs(r.iloc[-1]) / sd:.0f}σ)"})
    return pd.DataFrame(flags, columns=["asset_id", "name", "issue", "last_date", "detail"])
