"""
Stocks — built-in universe and user-added tickers
=================================================

Stocks live in the same tables as every other market asset (`market_assets`,
`market_prices`): asset_class "Equity", subclass "Stock · <sector>", asset_id
"ST_<ticker>". `country` is the LISTING market (an ADR counts as US).

The built-in list below is code; tickers added on the Stocks page exist only in
`market_assets` and are merged into the catalog by `markets.set_user_assets`, so
the daily job, the Charts page and the portfolio tool pick them up as well.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

STOCK_PREFIX = "Stock · "
SECTORS = ["Technology", "Communication", "Consumer Cyclical", "Consumer Defensive", "Healthcare",
           "Financials", "Industrials", "Energy", "Materials", "Utilities", "Real Estate", "ETF", "Other"]
# Yahoo's sector names → ours
_SECTOR_MAP = {"Communication Services": "Communication", "Financial Services": "Financials",
               "Basic Materials": "Materials"}


def stock_id(ticker: str) -> str:
    return "ST_" + re.sub(r"[^A-Z0-9]", "_", ticker.upper())


# (ticker, name, sector, listing country, region, currency) — the main global companies, each on its
# home exchange (TSMC in Taipei, ASML in Amsterdam...), so prices are in local currency.
_US = [
    ("NVDA", "Nvidia", "Technology"), ("AAPL", "Apple", "Technology"), ("MSFT", "Microsoft", "Technology"),
    ("AVGO", "Broadcom", "Technology"), ("ORCL", "Oracle", "Technology"), ("AMD", "AMD", "Technology"),
    ("MU", "Micron", "Technology"), ("CSCO", "Cisco", "Technology"), ("PLTR", "Palantir", "Technology"),
    ("GOOGL", "Alphabet", "Communication"), ("META", "Meta", "Communication"),
    ("NFLX", "Netflix", "Communication"), ("AMZN", "Amazon", "Consumer Cyclical"),
    ("TSLA", "Tesla", "Consumer Cyclical"), ("HD", "Home Depot", "Consumer Cyclical"),
    ("WMT", "Walmart", "Consumer Defensive"), ("COST", "Costco", "Consumer Defensive"),
    ("PG", "Procter & Gamble", "Consumer Defensive"), ("KO", "Coca-Cola", "Consumer Defensive"),
    ("LLY", "Eli Lilly", "Healthcare"), ("JNJ", "Johnson & Johnson", "Healthcare"),
    ("ABBV", "AbbVie", "Healthcare"), ("UNH", "UnitedHealth", "Healthcare"),
    ("BRK-B", "Berkshire Hathaway", "Financials"), ("JPM", "JPMorgan", "Financials"),
    ("V", "Visa", "Financials"), ("MA", "Mastercard", "Financials"),
    ("BAC", "Bank of America", "Financials"), ("GS", "Goldman Sachs", "Financials"),
    ("XOM", "Exxon Mobil", "Energy"), ("CAT", "Caterpillar", "Industrials"), ("GE", "GE Aerospace", "Industrials"),
]
STOCK_LIST = [
    *[(*row, "US", "Americas", "USD") for row in _US],
    ("ASML.AS", "ASML", "Technology", "NL", "Europe", "EUR"),
    ("SAP.DE", "SAP", "Technology", "DE", "Europe", "EUR"),
    ("SIE.DE", "Siemens", "Industrials", "DE", "Europe", "EUR"),
    ("MC.PA", "LVMH", "Consumer Cyclical", "FR", "Europe", "EUR"),
    ("NESN.SW", "Nestlé", "Consumer Defensive", "CH", "Europe", "CHF"),
    ("NOVN.SW", "Novartis", "Healthcare", "CH", "Europe", "CHF"),
    ("NOVO-B.CO", "Novo Nordisk", "Healthcare", "DK", "Europe", "DKK"),
    ("AZN.L", "AstraZeneca", "Healthcare", "GB", "Europe", "GBp"),
    ("SHEL.L", "Shell", "Energy", "GB", "Europe", "GBp"),
    ("HSBA.L", "HSBC", "Financials", "GB", "Europe", "GBp"),
    ("2330.TW", "TSMC", "Technology", "TW", "Asia-Pacific", "TWD"),
    ("005930.KS", "Samsung", "Technology", "KR", "Asia-Pacific", "KRW"),
    ("000660.KS", "SK Hynix", "Technology", "KR", "Asia-Pacific", "KRW"),
    ("0700.HK", "Tencent", "Communication", "HK", "Asia-Pacific", "HKD"),
    ("9988.HK", "Alibaba", "Consumer Cyclical", "HK", "Asia-Pacific", "HKD"),
    ("7203.T", "Toyota", "Consumer Cyclical", "JP", "Asia-Pacific", "JPY"),
    ("RELIANCE.NS", "Reliance", "Energy", "IN", "Asia-Pacific", "INR"),
    ("2222.SR", "Saudi Aramco", "Energy", "SA", "Middle East & Africa", "SAR"),
]

# In the first version of the list. Their rows may still be in `market_assets`, so without this they
# would look user-added. A retired ticker comes back if the user adds it (add_ticker sets quote = USER_MARK).
USER_MARK = "added"
RETIRED_IDS = {stock_id(t) for t in (
    "VALE3.SA PETR4.SA ITUB4.SA BBDC4.SA BBAS3.SA BPAC11.SA B3SA3.SA WEGE3.SA EMBJ3.SA RENT3.SA ABEV3.SA "
    "RADL3.SA LREN3.SA SUZB3.SA GGBR4.SA PRIO3.SA AXIA3.SA EQTL3.SA SBSP3.SA VIVT3.SA "
    "NU MELI TSM ASML SAP BABA NVO").split()}

# Exchange time zone → (listing country, region); the region sets when a day's close is stored
_TZ = {
    "America/Sao_Paulo": ("BR", "Americas"), "America/New_York": ("US", "Americas"),
    "America/Toronto": ("CA", "Americas"), "America/Mexico_City": ("MX", "Americas"),
    "America/Santiago": ("CL", "Americas"), "America/Bogota": ("CO", "Americas"),
    "America/Argentina/Buenos_Aires": ("AR", "Americas"), "America/Buenos_Aires": ("AR", "Americas"),
    "Europe/London": ("GB", "Europe"), "Europe/Berlin": ("DE", "Europe"), "Europe/Paris": ("FR", "Europe"),
    "Europe/Madrid": ("ES", "Europe"), "Europe/Rome": ("IT", "Europe"), "Europe/Amsterdam": ("NL", "Europe"),
    "Europe/Zurich": ("CH", "Europe"), "Europe/Stockholm": ("SE", "Europe"),
    "Europe/Copenhagen": ("DK", "Europe"), "Europe/Oslo": ("NO", "Europe"),
    "Europe/Lisbon": ("PT", "Europe"), "Europe/Brussels": ("BE", "Europe"),
    "Asia/Tokyo": ("JP", "Asia-Pacific"), "Asia/Hong_Kong": ("HK", "Asia-Pacific"),
    "Asia/Shanghai": ("CN", "Asia-Pacific"), "Asia/Seoul": ("KR", "Asia-Pacific"),
    "Asia/Taipei": ("TW", "Asia-Pacific"), "Asia/Kolkata": ("IN", "Asia-Pacific"),
    "Asia/Singapore": ("SG", "Asia-Pacific"), "Australia/Sydney": ("AU", "Asia-Pacific"),
    "Asia/Jerusalem": ("IL", "Middle East & Africa"), "Asia/Riyadh": ("SA", "Middle East & Africa"),
    "Africa/Johannesburg": ("ZA", "Middle East & Africa"),
}


class TickerError(ValueError):
    """A ticker that cannot be added; the message is meant for the user."""


@dataclass(frozen=True)
class TickerInfo:
    ticker: str
    name: str
    sector: str
    country: str
    region: str
    currency: str


def normalize_ticker(raw: str) -> str:
    """Upper-case; bare B3 codes get Yahoo's suffix (ITSA4 → ITSA4.SA)."""
    t = raw.strip().upper()
    if re.fullmatch(r"[A-Z][A-Z0-9]{3}\d{1,2}", t):
        t += ".SA"
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9.\-]{0,14}", t):
        raise TickerError(f"“{raw.strip()}” is not a valid stock ticker.")
    return t


def lookup(ticker: str) -> TickerInfo:
    """Name, listing and sector from Yahoo. Raises TickerError if it is not a stock or ETF."""
    import yfinance as yf

    try:
        tk = yf.Ticker(ticker)
        tk.history(period="5d")
        meta = tk.history_metadata or {}
    except Exception as e:
        raise TickerError(f"Yahoo did not answer for {ticker} ({type(e).__name__}). Try again in a minute.") from e
    kind = meta.get("instrumentType")
    if kind is None:
        raise TickerError(f"Yahoo has no data for {ticker}. Check the ticker as written on finance.yahoo.com "
                          "(e.g. ITSA4.SA, 7203.T, MC.PA).")
    if kind not in ("EQUITY", "ETF"):
        raise TickerError(f"{ticker} is a {kind.lower()}, not a stock or ETF.")
    tz = meta.get("exchangeTimezoneName") or ""
    if tz not in _TZ:
        raise TickerError(f"{ticker} trades on an exchange that is not supported yet (time zone {tz or 'unknown'}).")
    sector = "ETF" if kind == "ETF" else "Other"
    if kind == "EQUITY":
        try:   # the sector is a nice-to-have: never block on it
            hit = [q for q in yf.Search(ticker, max_results=5, news_count=0).quotes if q.get("symbol") == ticker]
            s = (hit[0].get("sector") if hit else None) or "Other"
            sector = _SECTOR_MAP.get(s, s)
        except Exception:
            pass
    name = meta.get("longName") or meta.get("shortName") or ticker
    return TickerInfo(ticker, name, sector if sector in SECTORS else "Other", *_TZ[tz], meta.get("currency") or "")
