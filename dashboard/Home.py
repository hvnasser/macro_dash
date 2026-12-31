"""Main entry point for the Macro Dashboard — defines the sidebar navigation."""

import streamlit as st

st.set_page_config(page_title="Macro Dashboard", page_icon="📊", layout="wide")


def home():
    st.title("Macro Dashboard")
    st.markdown(
        """
**DI**
- **DI Curve** — Brazilian interbank yield curve (B3 DI1 futures)
- **COPOM Pricing** — SELIC path implied by the DI curve, meeting by meeting

**Dados Brasil**
- **Crédito** — BCB monthly credit statistics
- **IPCA** — breakdowns, cores, MoM SA / MM3M SAAR / YoY
- **IBC-Br** — BCB economic activity index, total and sectors

**Mercados**
- **Market Monitor** — daily cross-asset snapshot: equities, FX, rates, credit, commodities, crypto, vol
- **Stocks** — the same monitor for single stocks (Brazil, US, ADRs); add any ticker
- **Market Charts** — performance, rankings, spreads & ratios, correlations

**Dados**
- **Update Data** — download and recalculate everything stored in Supabase
"""
    )


nav = st.navigation({
    "": [st.Page(home, title="Home", icon="🏠", default=True)],
    "DI": [
        st.Page("views/di_curve_page.py", title="DI Curve", icon="📈"),
        st.Page("views/copom_pricing_page.py", title="COPOM Pricing", icon="🏦"),
    ],
    "Dados Brasil": [
        st.Page("views/credit_page.py", title="Crédito", icon="💳"),
        st.Page("views/ipca_page.py", title="IPCA", icon="🛒"),
        st.Page("views/ibc_br_page.py", title="IBC-Br", icon="🏭"),
    ],
    "Mercados": [
        st.Page("views/market_monitor_page.py", title="Market Monitor", icon="🌎"),
        st.Page("views/stocks_page.py", title="Stocks", icon="🏢"),
        st.Page("views/market_charts_page.py", title="Market Charts", icon="📊"),
    ],
    "Dados": [
        st.Page("views/update_data_page.py", title="Update Data", icon="🔄"),
    ],
})
nav.run()
