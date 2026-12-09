"""Backfill historical candles from Binance's free public klines API (no key).

    python -m cryptostream.backfill --interval 1m --days 30 --bigquery
    python -m cryptostream.backfill --interval 1d --days 1825 --csv data/sample/klines_1d.csv.gz

Rows land in `crypto_raw.klines` with data_source = "binance_rest", kept apart
from the live stream. dbt fills only the gaps the live stream did not cover.
Docs: https://developers.binance.com/docs/binance-spot-api-docs/rest-api/market-data-endpoints
"""

from __future__ import annotations

import argparse
import csv
import gzip
import json
import logging
import os
import time
import urllib.parse
import urllib.request
from datetime import UTC, datetime, timedelta

from .config import DEFAULT_SYMBOLS

log = logging.getLogger(__name__)
URL = "https://data-api.binance.vision/api/v3/klines"
INTERVAL_MS = {"1m": 60_000, "1h": 3_600_000, "1d": 86_400_000}
FIELDS = [
    "data_source", "candle_interval", "symbol", "open_time", "open", "high", "low", "close",
    "volume", "quote_volume", "buy_volume", "trade_count", "loaded_at",
]  # fmt: skip


def parse_kline(row: list, symbol: str, interval: str, loaded_at: str) -> dict:
    """One Binance kline array -> one row for crypto_raw.klines."""
    return {
        "data_source": "binance_rest",
        "candle_interval": interval,
        "symbol": symbol,
        "open_time": datetime.fromtimestamp(int(row[0]) / 1000, UTC).strftime("%Y-%m-%d %H:%M:%S"),
        "open": float(row[1]),
        "high": float(row[2]),
        "low": float(row[3]),
        "close": float(row[4]),
        "volume": float(row[5]),
        "quote_volume": float(row[7]),
        "trade_count": int(row[8]),
        "buy_volume": float(row[9]),
        "loaded_at": loaded_at,
    }


def fetch(symbol: str, interval: str, start_ms: int, end_ms: int) -> list[list]:
    """All closed klines between start and end, 1,000 per request, politely paced."""
    rows: list[list] = []
    step = INTERVAL_MS[interval]
    cursor = start_ms
    while cursor < end_ms:
        q = urllib.parse.urlencode(
            {"symbol": symbol, "interval": interval, "startTime": cursor, "endTime": end_ms, "limit": 1000}
        )
        req = urllib.request.Request(f"{URL}?{q}", headers={"User-Agent": "crypto-stream-pipeline/0.1"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            batch = json.load(resp)
        if not batch:
            break
        rows += batch
        cursor = int(batch[-1][0]) + step
        time.sleep(0.2)  # well under Binance's request-weight limit
    now_ms = int(time.time() * 1000)
    return [r for r in rows if int(r[6]) < now_ms]  # drop the candle that is still open


def backfill(interval: str, days: int, symbols: list[str]) -> list[dict]:
    end = datetime.now(UTC)
    start = end - timedelta(days=days)
    loaded_at = end.strftime("%Y-%m-%d %H:%M:%S")
    out: list[dict] = []
    for s in symbols:
        raw = fetch(s, interval, int(start.timestamp() * 1000), int(end.timestamp() * 1000))
        out += [parse_kline(r, s, interval, loaded_at) for r in raw]
        log.info("%s %s: %d candles", s, interval, len(raw))
    return out


def write_csv(rows: list[dict], path: str) -> None:
    with gzip.open(path, "wt", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)


def load_bigquery(rows: list[dict], project: str, table: str = "crypto_raw.klines") -> None:
    """Batch load job: free in BigQuery, unlike streaming inserts."""
    from google.cloud import bigquery

    client = bigquery.Client(project=project)
    job = client.load_table_from_json(
        rows, f"{project}.{table}", job_config=bigquery.LoadJobConfig(write_disposition="WRITE_APPEND")
    )
    job.result()
    log.info("loaded %d rows into %s", len(rows), table)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--interval", choices=list(INTERVAL_MS), required=True)
    p.add_argument("--days", type=int, required=True)
    p.add_argument("--symbols", default=DEFAULT_SYMBOLS)
    p.add_argument("--bigquery", action="store_true")
    p.add_argument("--csv")
    a = p.parse_args()
    rows = backfill(a.interval, a.days, [s.strip().upper() for s in a.symbols.split(",")])
    if a.csv:
        write_csv(rows, a.csv)
    if a.bigquery:
        load_bigquery(rows, os.environ["GCP_PROJECT"])
    if not (a.csv or a.bigquery):
        print(json.dumps(rows[:3], indent=2), f"... {len(rows)} rows")


if __name__ == "__main__":
    main()
