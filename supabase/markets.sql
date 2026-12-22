-- =============================================================================
-- Macro securities & assets — run once in the Supabase SQL editor.
--
-- market_assets : catalog, synced from data_pipeline/markets.py (metadata,
--                 overwritten on each sync)
-- market_prices : one row per asset per day. Gaps (holidays) are simply no row.
--                 FRED/DI rows are never overwritten; Yahoo's last 10 days are
--                 refreshed each run (Yahoo revises recent closes).
-- =============================================================================

create table if not exists market_assets (
    asset_id       text primary key,          -- e.g. 'EQ_US_SPX'
    name           text not null,
    asset_class    text not null check (asset_class in ('FX','Commodity','Rates','Equity','Credit','Others')),
    subclass       text,                      -- Index, Sector ETF, G10, EM, Energy, Govt 10Y, OAS, Crypto...
    country        text,                      -- ISO-2, EU, EM, Global
    region         text,                      -- Americas, Europe, Asia-Pacific, Middle East & Africa, Global
    unit           text,                      -- index, USD, rate, %, USD/bbl...
    quote          text,                      -- FX direction, e.g. 'BRL per USD'
    source         text not null,             -- yahoo, fred, di
    source_ticker  text not null,
    close_brt      text,                      -- time after which a day's price is stored (BRT)
    updated_at     timestamptz not null default now()
);

create table if not exists market_prices (
    asset_id      text        not null references market_assets(asset_id),
    ref_date      date        not null,
    close         numeric     not null,
    adj_close     numeric,                    -- Yahoo dividend/split-adjusted close
    collected_at  timestamptz not null default now(),
    primary key (asset_id, ref_date)
);
create index if not exists market_prices_date_idx on market_prices (ref_date);

create or replace view market_prices_latest as
select asset_id, max(ref_date) as last_date, count(*) as n_rows
from market_prices
group by asset_id;
