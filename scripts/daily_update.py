"""
Daily DI update — download missing B3 settlements and build curve vertices.

Idempotent: every run looks at the last LOOKBACK_BDAYS business days, downloads
whatever is missing from `di_futures_raw`, and (re)builds `di_curve_vertices`
for those dates.  A skipped or failed run is healed by the next one.

Exit code 1 only when the most recent PAST business day is still missing
(today's file may legitimately not be published yet).  Every run is logged to
the `pipeline_runs` table.

    uv run python scripts/daily_update.py
"""

from __future__ import annotations

import os
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from data_pipeline.di_status import BRT, stored_counts, sync_settlements, target_dates  # noqa: E402
from utils.db import get_client  # noqa: E402


def log_run(client, row: dict) -> None:
    try:
        client.table("pipeline_runs").insert(row).execute()
    except Exception as e:
        print(f"WARNING: could not write pipeline_runs: {e}")


def main() -> int:
    now = datetime.now(BRT)
    started = datetime.now(ZoneInfo("UTC")).isoformat()
    client = get_client()
    targets = target_dates(now)
    raw = set(stored_counts(client, "di_futures_raw", targets[0]))
    vertices = set(stored_counts(client, "di_curve_vertices", targets[0]))

    result = sync_settlements(targets, raw, vertices)
    saved, rebuilt = result["saved"], result["rebuilt"]
    not_published, failed = result["not_published"], result["failed"]

    last_past = max(d for d in targets if d < now.date()).isoformat()
    if last_past not in raw:
        status = "error"
    elif failed or not_published:
        status = "warning"
    else:
        status = "ok"

    summary = (
        f"status={status} | saved={saved or '-'} | rebuilt={rebuilt or '-'} | "
        f"not published={not_published or '-'} | failed={failed or '-'} | "
        f"checked {targets[0]}..{targets[-1]} (BRT now {now:%Y-%m-%d %H:%M})"
    )
    print(summary)
    if path := os.environ.get("GITHUB_STEP_SUMMARY"):
        Path(path).write_text(f"### Daily DI update: {status}\n\n{summary}\n", encoding="utf-8")

    log_run(client, {
        "started_at": started,
        "finished_at": datetime.now(ZoneInfo("UTC")).isoformat(),
        "trigger": os.environ.get("GITHUB_EVENT_NAME", "manual"),
        "status": status,
        "saved_dates": saved,
        "rebuilt_dates": rebuilt,
        "missing_dates": not_published + list(failed),
        "message": summary[:2000],
    })

    if status == "error":
        print(f"ERROR: {last_past} is still missing from di_futures_raw.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
