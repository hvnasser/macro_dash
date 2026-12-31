"""In-memory store for the live DI snapshot, shared by the DI and COPOM pages.

Lives as long as the Streamlit process; never written to Supabase.
Keys: quotes, trade_date, fetched_at, overrides ({contract_code: decimal rate}).
"""

import streamlit as st


@st.cache_resource
def live_store() -> dict:
    return {"quotes": None, "trade_date": None, "fetched_at": None, "overrides": {}}


@st.cache_resource
def market_live_store() -> dict:
    """Intraday market quotes for the Market Monitor: {quotes, fetched_at}."""
    return {"quotes": None, "fetched_at": None}


@st.cache_resource
def stocks_live_store() -> dict:
    """Intraday quotes for the Stocks page: {quotes, fetched_at}."""
    return {"quotes": None, "fetched_at": None}
