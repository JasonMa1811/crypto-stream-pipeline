"""Record raw Binance aggTrade messages for the demo, plus recent Bank Negara USD/MYR rates.

    python scripts/record_sample.py --minutes 30

Writes data/sample/binance_aggtrades.jsonl.gz and data/sample/fx_usd_myr.csv.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import gzip
import sys
import time
from pathlib import Path

import websockets

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cryptostream.backfill import backfill, write_csv  # noqa: E402
from cryptostream.config import DEFAULT_SYMBOLS  # noqa: E402
from cryptostream.fx import fetch_recent  # noqa: E402
from cryptostream.sources.binance import stream_url  # noqa: E402

OUT = ROOT / "data" / "sample"


async def record(minutes: float) -> int:
    n = 0
    end = time.time() + minutes * 60
    with gzip.open(OUT / "binance_aggtrades.jsonl.gz", "wt", compresslevel=9) as f:
        async with websockets.connect(stream_url(DEFAULT_SYMBOLS.split(","))) as ws:
            while time.time() < end:
                f.write(await asyncio.wait_for(ws.recv(), 30) + "\n")
                n += 1
    return n


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--minutes", type=float, default=30, help="0 keeps the existing trade recording")
    a = p.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    if a.minutes > 0:
        print("recorded", asyncio.run(record(a.minutes)), "messages")
    rows = fetch_recent(45)
    with (OUT / "fx_usd_myr.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["rate_date", "myr_per_usd"])
        w.writeheader()
        w.writerows(rows)
    print("saved", len(rows), "FX rates")
    symbols = DEFAULT_SYMBOLS.split(",")
    # Historical candles so the demo's long chart ranges have data.
    for interval, days in (("1m", 1), ("1h", 90), ("1d", 1825)):
        candles = backfill(interval, days, symbols)
        write_csv(candles, str(OUT / f"klines_{interval}.csv.gz"))
        print("saved", len(candles), interval, "candles")


if __name__ == "__main__":
    main()
