"""
Stocks — built-in universe and user-added tickers
=================================================

Stocks live in the same tables as every other market asset (`market_assets`,
`market_prices`): asset_class "Equity", subclass "Stock · <sector>", asset_id
"ST_<ticker>". `country` is the LISTING market (ADRs count as US).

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


# (ticker, name, sector); B3 tickers end in .SA
STOCK_LIST = [
    # Brazil (B3)
    ("VALE3.SA", "Vale", "Materials"), ("PETR4.SA", "Petrobras PN", "Energy"),
    ("ITUB4.SA", "Itaú Unibanco PN", "Financials"), ("BBDC4.SA", "Bradesco PN", "Financials"),
    ("BBAS3.SA", "Banco do Brasil", "Financials"), ("BPAC11.SA", "BTG Pactual", "Financials"),
    ("B3SA3.SA", "B3", "Financials"), ("WEGE3.SA", "WEG", "Industrials"),
    ("EMBJ3.SA", "Embraer", "Industrials"), ("RENT3.SA", "Localiza", "Industrials"),
    ("ABEV3.SA", "Ambev", "Consumer Defensive"), ("RADL3.SA", "RD Saúde", "Healthcare"),
    ("LREN3.SA", "Lojas Renner", "Consumer Cyclical"), ("SUZB3.SA", "Suzano", "Materials"),
    ("GGBR4.SA", "Gerdau PN", "Materials"), ("PRIO3.SA", "PRIO", "Energy"),
    ("AXIA3.SA", "Axia (Eletrobras)", "Utilities"), ("EQTL3.SA", "Equatorial", "Utilities"),
    ("SBSP3.SA", "Sabesp", "Utilities"), ("VIVT3.SA", "Vivo", "Communication"),
    # United States
    ("NVDA", "Nvidia", "Technology"), ("AAPL", "Apple", "Technology"), ("MSFT", "Microsoft", "Technology"),
    ("AVGO", "Broadcom", "Technology"), ("ORCL", "Oracle", "Technology"), ("AMD", "AMD", "Technology"),
    ("PLTR", "Palantir", "Technology"), ("GOOGL", "Alphabet", "Communication"),
    ("META", "Meta", "Communication"), ("NFLX", "Netflix", "Communication"),
    ("AMZN", "Amazon", "Consumer Cyclical"), ("TSLA", "Tesla", "Consumer Cyclical"),
    ("WMT", "Walmart", "Consumer Defensive"), ("COST", "Costco", "Consumer Defensive"),
    ("KO", "Coca-Cola", "Consumer Defensive"), ("LLY", "Eli Lilly", "Healthcare"),
    ("UNH", "UnitedHealth", "Healthcare"), ("BRK-B", "Berkshire Hathaway", "Financials"),
    ("JPM", "JPMorgan", "Financials"), ("V", "Visa", "Financials"), ("GS", "Goldman Sachs", "Financials"),
    ("XOM", "Exxon Mobil", "Energy"), ("CAT", "Caterpillar", "Industrials"),
    # Foreign companies listed in the US
    ("NU", "Nubank", "Financials"), ("MELI", "Mercado Libre", "Consumer Cyclical"),
    ("TSM", "TSMC ADR", "Technology"), ("ASML", "ASML ADR", "Technology"), ("SAP", "SAP ADR", "Technology"),
    ("BABA", "Alibaba ADR", "Consumer Cyclical"), ("NVO", "Novo Nordisk ADR", "Healthcare"),
]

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
