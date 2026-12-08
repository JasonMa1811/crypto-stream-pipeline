"""Daily USD/MYR rate from Bank Negara Malaysia's free Open API (no key).

Run daily by GitHub Actions before dbt:
    python -m cryptostream.fx --days 10 --bigquery
Docs: https://apikijangportal.bnm.gov.my/
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import urllib.request
from datetime import UTC, date, datetime, timedelta

log = logging.getLogger(__name__)
BASE = "https://api.bnm.gov.my/public/exchange-rate/USD"
HEADERS = {"Accept": "application/vnd.BNM.API.v1+json", "User-Agent": "crypto-stream-pipeline/0.1"}


def parse_rates(payload: dict) -> list[dict]:
    """Turn a BNM response (one day or a month) into rows of {rate_date, myr_per_usd}."""
    data = payload.get("data", {})
    rates = data.get("rate", [])
    if isinstance(rates, dict):
        rates = [rates]
    unit = float(data.get("unit", 1) or 1)
    rows = []
    for r in rates:
        mid = r.get("middle_rate")
        if mid is None and r.get("buying_rate") is not None and r.get("selling_rate") is not None:
            mid = (float(r["buying_rate"]) + float(r["selling_rate"])) / 2
        if mid is None or not r.get("date"):
            continue
        rows.append({"rate_date": r["date"], "myr_per_usd": round(float(mid) / unit, 6)})
    return rows


def fetch_month(year: int, month: int) -> list[dict]:
    url = f"{BASE}/year/{year}/month/{month}?session=1200&quote=rm"
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return parse_rates(json.load(resp))


def fetch_recent(days: int, today: date | None = None) -> list[dict]:
    today = today or datetime.now(UTC).date()
    months = sorted({((today - timedelta(d)).year, (today - timedelta(d)).month) for d in range(days + 1)})
    cutoff = (today - timedelta(days)).isoformat()
    rows: list[dict] = []
    for y, m in months:
        rows += [r for r in fetch_month(y, m) if r["rate_date"] >= cutoff]
    return rows


def load_bigquery(rows: list[dict], project: str, table: str = "crypto_raw.fx_usd_myr") -> None:
    from google.cloud import bigquery

    client = bigquery.Client(project=project)
    loaded_at = datetime.now(UTC).isoformat()
    job = client.load_table_from_json(
        [{**r, "loaded_at": loaded_at} for r in rows],
        f"{project}.{table}",
        job_config=bigquery.LoadJobConfig(write_disposition="WRITE_APPEND"),
    )
    job.result()
    log.info("loaded %d FX rows into %s", len(rows), table)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--days", type=int, default=10)
    p.add_argument("--bigquery", action="store_true", help="load into BigQuery (needs GCP_PROJECT)")
    a = p.parse_args()
    rows = fetch_recent(a.days)
    if not rows:
        raise SystemExit("Bank Negara returned no rates")
    if a.bigquery:
        load_bigquery(rows, os.environ["GCP_PROJECT"])
    else:
        print(json.dumps(rows, indent=2))


if __name__ == "__main__":
    main()
