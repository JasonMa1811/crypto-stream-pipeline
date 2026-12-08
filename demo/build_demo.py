"""Build the local demo with no cloud account or keys.

1. Replays real recorded Binance trades through the same stream code used in production.
2. Writes bars and alerts into a local DuckDB file (stands in for BigQuery).
3. Loads sample Bank Negara USD/MYR rates.
4. Runs every dbt model and test on it.

Usage:  python demo/build_demo.py      then   streamlit run dashboard/app.py
"""

from __future__ import annotations

import asyncio
import csv
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cryptostream.config import Settings  # noqa: E402
from cryptostream.pipeline import Pipeline  # noqa: E402
from cryptostream.sinks import DuckDBSink  # noqa: E402

DB = ROOT / "demo" / "warehouse.duckdb"
SAMPLE = ROOT / "data" / "sample" / "binance_aggtrades.jsonl.gz"
FX = ROOT / "data" / "sample" / "fx_usd_myr.csv"


def main() -> None:
    for p in (DB, DB.with_suffix(".duckdb.wal")):
        p.unlink(missing_ok=True)

    print(f"1/3 Replaying {SAMPLE.name} through the stream pipeline ...")
    s = Settings()
    s.source, s.replay_file, s.replay_speed = "replay", str(SAMPLE), 0
    # Lower threshold so the short sample shows how alerts look.
    s.spike_threshold_pct = float(os.environ.get("SPIKE_THRESHOLD_PCT", "0.15"))
    pipeline = Pipeline(s, DuckDBSink(DB))
    asyncio.run(pipeline.run())
    w = pipeline.windows.stats
    print(f"    {w.trades_in:,} trades -> {w.bars_out:,} one-second bars, {pipeline.alerts_out} spike alerts")

    print("2/3 Loading sample Bank Negara USD/MYR rates ...")
    import duckdb

    con = duckdb.connect(str(DB))
    con.execute(
        "create or replace table crypto_raw.fx_usd_myr (rate_date date, myr_per_usd double, loaded_at timestamp)"
    )
    with FX.open() as f:
        rows = [(r["rate_date"], float(r["myr_per_usd"])) for r in csv.DictReader(f)]
    con.executemany("insert into crypto_raw.fx_usd_myr values (?, ?, current_timestamp)", rows)
    con.close()

    print("3/3 Running dbt models and tests (DuckDB target) ...")
    env = {**os.environ, "DBT_TARGET": "demo", "DUCKDB_PATH": str(DB)}
    subprocess.run(
        ["dbt", "build", "--project-dir", "dbt", "--profiles-dir", "dbt", "--exclude", "source:*"],
        cwd=ROOT,
        env=env,
        check=True,
    )
    print("\nDone. Start the dashboard with:  streamlit run dashboard/app.py")


if __name__ == "__main__":
    main()
