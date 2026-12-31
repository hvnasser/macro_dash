"""
Daily market-data update — sync the asset catalog and download new prices.

Idempotent: re-fetches the last LOOKBACK_DAYS for every asset, and the full
history for new assets and for those Yahoo restated (split or dividend).
Includes the tickers added on the Stocks page.
Exit code 1 if any asset failed, so GitHub notifies.

    uv run python scripts/market_update.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from data_pipeline.markets import update_market_data  # noqa: E402


def main() -> int:
    res = update_market_data()
    errors = res[res["error"] != ""]
    summary = (f"assets={len(res)} | rows added={int(res['rows_added'].sum()):,} | "
               f"latest={res['last_date'].dropna().max()} | "
               f"restated={int(res['history_restated'].sum())} | errors={len(errors)}")
    print(summary)
    if not errors.empty:
        print(errors[["asset_id", "error"]].to_string(index=False))
    if path := os.environ.get("GITHUB_STEP_SUMMARY"):
        body = f"### Market data update\n\n{summary}\n"
        if not errors.empty:
            body += "\n```\n" + errors[["asset_id", "error"]].to_string(index=False) + "\n```\n"
        with open(path, "a", encoding="utf-8") as f:
            f.write(body)
    return 1 if not errors.empty else 0


if __name__ == "__main__":
    sys.exit(main())
