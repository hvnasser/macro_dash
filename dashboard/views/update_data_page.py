"""
Data Management — Download & Calculate
========================================
Central place to update all data in the database.
"""

import os
import sys
from datetime import date, timedelta

import pandas as pd
import streamlit as st
from bizdays import Calendar

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from dashboard.settlement_check import render_panel
from dashboard.market_table import refresh_catalog
from data_pipeline.bcb_meetings import populate_meetings
from data_pipeline.credit import CREDIT_SERIES, update_credit_data
from data_pipeline.ibcbr import update_ibcbr_data
from data_pipeline.ipca import ITEMS as IPCA_ITEMS
from data_pipeline.ipca import update_ipca_data
from data_pipeline import markets
from data_pipeline.di_curve import (
    fetch_di_settlements,
    recalculate_curve_from_db,
    save_raw_settlements,
    load_available_dates,
)

st.set_page_config(page_title="Data Management", layout="wide")
st.title("Data Management")

st.subheader("DI settlement check")
render_panel()
st.divider()

_CAL = Calendar.load("ANBIMA")


def _biz_days_in_range(start: date, end: date) -> list[date]:
    """Return all ANBIMA business days between start and end (inclusive)."""
    days = []
    d = start
    while d <= end:
        if _CAL.isbizday(d):
            days.append(d)
        d += timedelta(days=1)
    return days


def _last_biz_day() -> date:
    return _CAL.offset(date.today(), -1)


# ---------------------------------------------------------------------------
# Section 1 — DI Raw Settlements
# ---------------------------------------------------------------------------
st.subheader("① DI Raw Settlements  (`di_futures_raw`)")
st.caption("Download DI1 settlement prices from B3 and save to Supabase.")

mode_raw = st.radio(
    "Date selection",
    ["Latest business day", "Specific date", "Date range"],
    horizontal=True,
    key="mode_raw",
)

if mode_raw == "Latest business day":
    raw_dates = [_last_biz_day()]
    st.info(f"Will download: **{raw_dates[0]}**")

elif mode_raw == "Specific date":
    raw_date = st.date_input("Date", value=_last_biz_day(), key="raw_single")
    raw_dates = [raw_date]

else:  # Date range
    c1, c2 = st.columns(2)
    raw_start = c1.date_input("From", value=_last_biz_day() - timedelta(days=30), key="raw_start")
    raw_end   = c2.date_input("To",   value=_last_biz_day(), key="raw_end")
    raw_dates = _biz_days_in_range(raw_start, raw_end)
    st.info(f"{len(raw_dates)} business days selected ({raw_start} → {raw_end})")

if st.button("⬇️ Download & Save raw settlements", type="primary"):
    total = len(raw_dates)
    progress = st.progress(0, text="Starting…")
    log = st.empty()
    ok, skipped, failed = 0, 0, 0

    for i, d in enumerate(raw_dates):
        progress.progress((i + 1) / total, text=f"Fetching {d}…")
        try:
            df_raw = fetch_di_settlements(d)
            if df_raw.empty:
                log.warning(f"{d}: no data — market holiday or data not yet published by B3")
                skipped += 1
            else:
                save_raw_settlements(df_raw)
                log.success(f"{d}: {len(df_raw)} contracts saved")
                ok += 1
        except Exception as e:
            err = str(e)
            if "404" in err:
                log.warning(f"{d}: data not yet available — B3 usually publishes after market close (~18:30 BRT). Try again later or select a prior date.")
            else:
                log.error(f"{d}: {err}")
            failed += 1

    progress.empty()
    st.cache_data.clear()
    st.success(f"Done — {ok} days saved · {skipped} skipped · {failed} failed")

st.divider()

# ---------------------------------------------------------------------------
# Section 2 — DI Curve Vertices
# ---------------------------------------------------------------------------
st.subheader("② DI Curve Vertices  (`di_curve_vertices`)")
st.caption(
    "Recalculate spot rates and forward rates from raw settlements already in the DB. "
    "No B3 download needed."
)

available = load_available_dates()  # dates already in di_curve_vertices

mode_curve = st.radio(
    "Date selection",
    ["Latest date in DB", "Specific date", "Date range", "All dates in DB"],
    horizontal=True,
    key="mode_curve",
)

if mode_curve == "Latest date in DB":
    curve_dates = [date.fromisoformat(available[0])] if available else []
    if curve_dates:
        st.info(f"Will recalculate: **{curve_dates[0]}**")
    else:
        st.warning("No dates found in di_curve_vertices.")

elif mode_curve == "Specific date":
    default_d = date.fromisoformat(available[0]) if available else _last_biz_day()
    c_date = st.date_input("Date", value=default_d, key="curve_single")
    curve_dates = [c_date]

elif mode_curve == "Date range":
    c1, c2 = st.columns(2)
    c_start = c1.date_input("From", value=_last_biz_day() - timedelta(days=30), key="curve_start")
    c_end   = c2.date_input("To",   value=_last_biz_day(), key="curve_end")
    curve_dates = _biz_days_in_range(c_start, c_end)
    st.info(f"{len(curve_dates)} business days selected")

else:  # All dates
    curve_dates = [date.fromisoformat(d) for d in available]
    st.info(f"{len(curve_dates)} dates in di_curve_vertices will be recalculated")

if st.button("⚙️ Calculate / Recalculate curve vertices", type="primary"):
    total = len(curve_dates)
    if total == 0:
        st.warning("No dates to process.")
    else:
        progress = st.progress(0, text="Starting…")
        log = st.empty()
        ok, skipped, failed = 0, 0, 0

        for i, d in enumerate(curve_dates):
            progress.progress((i + 1) / total, text=f"Processing {d}…")
            try:
                df_out = recalculate_curve_from_db(d)
                if df_out.empty:
                    log.warning(f"{d}: no raw data in DB — run download first")
                    skipped += 1
                else:
                    log.success(f"{d}: {len(df_out)} vertices calculated")
                    ok += 1
            except Exception as e:
                log.error(f"{d}: {e}")
                failed += 1

        progress.empty()
        st.cache_data.clear()
        st.success(f"Done — {ok} days calculated · {skipped} skipped · {failed} failed")

st.divider()

# ---------------------------------------------------------------------------
# Section 3 — BCB Meeting Calendar
# ---------------------------------------------------------------------------
st.subheader("③ BCB / COPOM Meeting Calendar  (`bcb_meetings`)")
st.caption(
    "Sync Supabase with the official 2025–2027 COPOM decision dates: "
    "adds missing dates and removes dates that are not in the official calendar."
)

if st.button("📅 Sync meetings calendar"):
    try:
        n, removed = populate_meetings()
        st.cache_data.clear()
        st.success(f"{n} official meetings synced." + (f" Removed: {', '.join(removed)}" if removed else ""))
    except Exception as e:
        st.error(str(e))

st.divider()

# ---------------------------------------------------------------------------
# Section 4 — Credit data (BCB SGS, monthly)
# ---------------------------------------------------------------------------
st.subheader("④ Credit data — BCB monthly  (`bcb_series`)")
st.caption(
    f"Downloads {len(CREDIT_SERIES)} BCB credit series (history since 2000) and stores new months "
    "and revisions (existing values are never overwritten). BCB publishes credit data "
    "around the end of each month."
)

if st.button("💳 Download / refresh credit data", type="primary"):
    bar = st.progress(0.0, text="Starting…")
    result = update_credit_data(lambda i, n, name: bar.progress(i / n, text=f"{name}…"))
    bar.empty()
    st.cache_data.clear()
    errors = result[result["error"] != ""]
    added = int(result["rows_added"].sum())
    latest = result["last_month"].dropna().max()
    if errors.empty:
        st.success(f"{added:,} new values saved · latest month: {latest}")
    else:
        st.warning(f"{added:,} new values saved · {len(errors)} series failed")
    with st.expander("Details per series", expanded=not errors.empty):
        st.dataframe(result, hide_index=True, width="stretch")

st.divider()

# ---------------------------------------------------------------------------
# Section 5 — IPCA (BCB SGS, monthly)
# ---------------------------------------------------------------------------
st.subheader("⑤ IPCA — BCB monthly  (`bcb_series` + `ipca_metrics`)")
st.caption(
    f"Downloads {sum(1 for i in IPCA_ITEMS if i.code)} IPCA series (groups, classifications, cores), "
    "stores new/revised raw values, then recalculates MoM SA, MM3M SAAR and YoY. "
    "IBGE releases the IPCA around the 10th of each month."
)

if st.button("📈 Download / refresh IPCA data", type="primary"):
    bar = st.progress(0.0, text="Starting…")
    result = update_ipca_data(lambda i, n, name: bar.progress(i / n, text=f"{name}…"))
    bar.empty()
    st.cache_data.clear()
    errors = result[result["error"] != ""]
    latest = result["last_month"].dropna().max()
    msg = f"{int(result['rows_added'].sum()):,} new raw values · metrics recalculated · latest month: {latest}"
    (st.success if errors.empty else st.warning)(msg + ("" if errors.empty else f" · {len(errors)} series failed"))
    with st.expander("Details per series", expanded=not errors.empty):
        st.dataframe(result, hide_index=True, width="stretch")

st.divider()

# ---------------------------------------------------------------------------
# Section 6 — IBC-Br (BCB SGS, monthly)
# ---------------------------------------------------------------------------
st.subheader("⑥ IBC-Br — BCB monthly  (`bcb_series`)")
st.caption(
    "Downloads the IBC-Br total and sectors (agro, industry, services, taxes, ex-agro), "
    "with and without seasonal adjustment. BCB re-estimates the SA series every month; "
    "revisions are kept as new rows. Released mid-month, ~2 months after the reference month."
)

if st.button("🏭 Download / refresh IBC-Br data", type="primary"):
    bar = st.progress(0.0, text="Starting…")
    result = update_ibcbr_data(lambda i, n, name: bar.progress(i / n, text=f"{name}…"))
    bar.empty()
    st.cache_data.clear()
    errors = result[result["error"] != ""]
    msg = f"{int(result['rows_added'].sum()):,} new values · latest month: {result['last_month'].dropna().max()}"
    (st.success if errors.empty else st.warning)(msg + ("" if errors.empty else f" · {len(errors)} series failed"))
    with st.expander("Details per series", expanded=not errors.empty):
        st.dataframe(result, hide_index=True, width="stretch")

st.divider()

# ---------------------------------------------------------------------------
# Section 7 — Market prices (Yahoo, FRED, DI)
# ---------------------------------------------------------------------------
refresh_catalog()
st.subheader("⑦ Market prices  (`market_assets` + `market_prices`)")
st.caption(
    f"{len(markets.ASSETS)} assets: equity indices & ETFs, stocks (built-in and added by you), FX, commodities, rates, credit, crypto and vol. "
    "Each run downloads the full history (from 2005) for new assets and re-checks the last 10 days. "
    "Yahoo revises recent closes, so those 10 days are overwritten each run; older history is frozen unless a "
    "split or dividend made Yahoo restate it (then that asset is re-downloaded in full). "
    "FX one-day spikes that fully revert (Yahoo bad prints) are removed. A day is saved only after that "
    "market's close (BRT)."
)

rebuild = st.checkbox(
    "Repair: re-download the full Yahoo history and overwrite it (removes frozen provisional closes "
    "and FX bad prints; takes a few minutes)",
    help="Normal runs already refresh the last 10 days. Use this once to clean data stored before that fix.",
)
if st.button("🌎 Download / refresh market prices", type="primary"):
    bar = st.progress(0.0, text="Starting…")
    result = markets.update_market_data(lambda i, n, name: bar.progress(i / n, text=f"{name}…"),
                                        rebuild_yahoo=rebuild)
    bar.empty()
    st.cache_data.clear()
    errors = result[result["error"] != ""]
    msg = f"{int(result['rows_added'].sum()):,} new prices · latest: {result['last_date'].dropna().max()}"
    (st.success if errors.empty else st.warning)(msg + ("" if errors.empty else f" · {len(errors)} asset(s) failed"))
    with st.expander("Details per asset", expanded=not errors.empty):
        st.dataframe(result, hide_index=True, width="stretch")


@st.cache_data(ttl=3600, show_spinner="Checking market data…")
def _market_quality():
    recent = markets.load_prices(start=date.today() - timedelta(days=200))
    return markets.quality_report(recent) if not recent.empty else None


with st.expander("Data quality — stale prices and suspicious jumps"):
    try:
        q = _market_quality()
        if q is None:
            st.info("No market prices stored yet.")
        elif q.empty:
            st.success("No stale assets or suspicious jumps.")
        else:
            st.warning(f"{len(q)} flag(s) to review — nothing is changed automatically.")
            st.dataframe(q, hide_index=True, width="stretch")
    except Exception as e:
        st.error(f"Could not check market data: {e}")

with st.expander(f"Asset catalog ({len(markets.ASSETS)})"):
    st.dataframe(pd.DataFrame([{
        "asset_id": a.asset_id, "name": a.name, "class": a.asset_class, "subclass": a.subclass,
        "country": a.country, "region": a.region, "unit": a.unit, "quote": a.quote,
        "source": a.source, "ticker": a.ticker,
    } for a in markets.ASSETS]), hide_index=True, width="stretch", height=500)

st.divider()

# ---------------------------------------------------------------------------
# Status overview
# ---------------------------------------------------------------------------
st.subheader("Database status")

try:
    from utils.db import get_client
    client = get_client()

    c1, c2, c3 = st.columns(3)

    # di_futures_raw
    r = client.table("di_futures_raw").select("ref_date", count="exact").execute()
    latest_raw = client.table("di_futures_raw").select("ref_date").order("ref_date", desc=True).limit(1).execute()
    c1.metric(
        "di_futures_raw",
        f"{r.count:,} rows",
        delta=f"latest: {latest_raw.data[0]['ref_date']}" if latest_raw.data else "empty",
        delta_color="off",
    )

    # di_curve_vertices
    r2 = client.table("di_curve_vertices").select("ref_date", count="exact").execute()
    latest_cv = client.table("di_curve_vertices").select("ref_date").order("ref_date", desc=True).limit(1).execute()
    c2.metric(
        "di_curve_vertices",
        f"{r2.count:,} rows",
        delta=f"latest: {latest_cv.data[0]['ref_date']}" if latest_cv.data else "empty",
        delta_color="off",
    )

    # bcb_meetings
    r3 = client.table("bcb_meetings").select("decision_date", count="exact").execute()
    latest_m = client.table("bcb_meetings").select("decision_date").order("decision_date", desc=True).limit(1).execute()
    c3.metric(
        "bcb_meetings",
        f"{r3.count:,} rows",
        delta=f"latest: {latest_m.data[0]['decision_date']}" if latest_m.data else "empty",
        delta_color="off",
    )
except Exception as e:
    st.error(f"Could not fetch DB status: {e}")

st.subheader("Automated runs (GitHub Actions, 21:05 BRT)")
try:
    runs = (
        client.table("pipeline_runs")
        .select("started_at, trigger, status, saved_dates, rebuilt_dates, missing_dates, message")
        .order("started_at", desc=True).limit(15).execute().data
    )
    if not runs:
        st.info("No automated runs logged yet.")
    else:
        last = runs[0]
        icon = {"ok": "✅", "warning": "⚠️", "error": "❌"}.get(last["status"], "")
        st.markdown(f"Last run: **{last['started_at'][:16].replace('T', ' ')} UTC** — {icon} {last['status']}")
        st.dataframe(pd.DataFrame(runs), hide_index=True, width="stretch")
except Exception as e:
    st.info(f"Run log unavailable — create `pipeline_runs` with supabase/automation.sql. ({e})")
