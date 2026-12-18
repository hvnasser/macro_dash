"""
DI settlement collection — which trading days we should have, and whether we do
================================================================================

Shared by the nightly job (scripts/daily_update.py) and the dashboard check, so
both use the same calendar rules:

- Trading day: ANBIMA business day, except Dec 24 / Dec 31 (no B3 session).
- Download attempts include today from ATTEMPT_TIME (B3 publishes ~18:30-20:00 BRT).
- Today counts as "missing" only after EXPECTED_TIME, so the check does not
  raise a false alarm while B3 is still publishing.
"""

from __future__ import annotations

import traceback
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from bizdays import Calendar

from data_pipeline.di_curve import (
    build_curve_vertices,
    fetch_di_settlements,
    recalculate_curve_from_db,
    save_curve_vertices,
    save_raw_settlements,
)
from utils.db import get_client

BRT = ZoneInfo("America/Sao_Paulo")
CAL = Calendar.load("ANBIMA")
LOOKBACK_BDAYS = 10
ATTEMPT_TIME = time(18, 30)
EXPECTED_TIME = time(20, 0)
PARTIAL_SHARE = 0.9   # fewer contracts than 90% of the window's median = partial download


def is_trading_day(d: date) -> bool:
    return CAL.isbizday(d) and (d.month, d.day) not in {(12, 24), (12, 31)}


def trading_days(end: date, n: int = LOOKBACK_BDAYS) -> list[date]:
    """Last n trading days up to and including `end`, oldest first."""
    out, d = [], end
    while len(out) < n:
        if is_trading_day(d):
            out.append(d)
        d -= timedelta(days=1)
    return sorted(out)


def target_dates(now: datetime, cutoff: time = ATTEMPT_TIME, n: int = LOOKBACK_BDAYS) -> list[date]:
    """Trading days to have (or try to download), today included only after `cutoff`."""
    end = now.date() if now.time() >= cutoff else now.date() - timedelta(days=1)
    return trading_days(end, n)


def stored_counts(client, table: str, since: date) -> Counter:
    """Rows per ref_date in `table` since `since`."""
    rows = (client.table(table).select("ref_date").gte("ref_date", since.isoformat())
            .range(0, 9999).execute().data)
    return Counter(r["ref_date"] for r in rows)


def sync_settlements(dates: list[date], raw: set[str], vertices: set[str],
                     refetch: set[str] = frozenset()) -> dict:
    """Download missing raw settlements and build missing curves for `dates`.

    `raw` / `vertices` are the ref_dates already stored (updated in place).
    `refetch`: dates to download again even if stored (partial downloads) — raw
    storage ignores rows it already has, so only the missing contracts are added.
    """
    saved, rebuilt, not_published, failed = [], [], [], {}
    for d in dates:
        iso = d.isoformat()
        try:
            if iso not in raw or iso in refetch:
                df_raw = fetch_di_settlements(d)
                if df_raw.empty:
                    not_published.append(iso)
                    continue
                save_raw_settlements(df_raw)
                save_curve_vertices(build_curve_vertices(df_raw, d))
                saved.append(iso)
                raw.add(iso)
                vertices.add(iso)
            elif iso not in vertices:
                if not recalculate_curve_from_db(d).empty:
                    rebuilt.append(iso)
                    vertices.add(iso)
        except Exception as e:
            failed[iso] = f"{type(e).__name__}: {e}"
            traceback.print_exc()
    return {"saved": saved, "rebuilt": rebuilt, "not_published": not_published, "failed": failed}


@dataclass
class SettlementStatus:
    checked_at: datetime
    expected: date                          # most recent settlement that should be stored
    days: list[date]                        # trading days checked, oldest first
    raw_counts: dict[str, int] = field(default_factory=dict)
    vertex_counts: dict[str, int] = field(default_factory=dict)
    missing_raw: list[date] = field(default_factory=list)
    missing_vertices: list[date] = field(default_factory=list)   # raw stored, curve not built
    partial: list[date] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not (self.missing_raw or self.missing_vertices or self.partial)

    @property
    def expected_collected(self) -> bool:
        return self.expected.isoformat() in self.raw_counts

    @property
    def to_fix(self) -> list[date]:
        return sorted(set(self.missing_raw) | set(self.missing_vertices) | set(self.partial))


def settlement_status(now: datetime | None = None) -> SettlementStatus:
    now = now or datetime.now(BRT)
    days = target_dates(now, cutoff=EXPECTED_TIME)
    client = get_client()
    raw = stored_counts(client, "di_futures_raw", days[0])
    vert = stored_counts(client, "di_curve_vertices", days[0])
    counts = sorted(raw[d.isoformat()] for d in days if raw[d.isoformat()])
    typical = counts[len(counts) // 2] if counts else 0
    out = SettlementStatus(
        checked_at=now, expected=days[-1], days=days,
        raw_counts={k: v for k, v in raw.items() if v}, vertex_counts={k: v for k, v in vert.items() if v},
    )
    for d in days:
        iso = d.isoformat()
        if not raw[iso]:
            out.missing_raw.append(d)
        elif not vert[iso]:
            out.missing_vertices.append(d)
        elif raw[iso] < PARTIAL_SHARE * typical:
            out.partial.append(d)
    return out


def fix_settlements(status: SettlementStatus) -> dict:
    """Download/build everything `status` flagged."""
    return sync_settlements(
        status.to_fix,
        raw=set(status.raw_counts), vertices=set(status.vertex_counts),
        refetch={d.isoformat() for d in status.partial},
    )
