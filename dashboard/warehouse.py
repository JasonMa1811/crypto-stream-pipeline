"""Data access for the dashboard: BigQuery when keys are set, the local demo DuckDB otherwise."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
DEMO_DB = ROOT / "demo" / "warehouse.duckdb"


def _naive_utc(df: pd.DataFrame) -> pd.DataFrame:
    """All timestamps leave this module as timezone-naive UTC, whichever backend served them."""
    for c in df.columns:
        if isinstance(df[c].dtype, pd.DatetimeTZDtype):
            df[c] = df[c].dt.tz_convert("UTC").dt.tz_localize(None)
    return df


class DuckDBBackend:
    mode = "demo"

    def __init__(self, path: Path = DEMO_DB) -> None:
        import duckdb

        self._con = duckdb.connect(str(path), read_only=True)

    def _q(self, sql: str, params: list | None = None) -> pd.DataFrame:
        return _naive_utc(self._con.execute(sql, params or []).df())

    def time_range(self) -> tuple[datetime, datetime]:
        lo, hi = self._con.execute("select min(window_start), max(window_start) from crypto_raw.bars_1s").fetchone()
        return lo, hi

    def recent_seconds(self, start: datetime, end: datetime) -> pd.DataFrame:
        return self._q(
            """select symbol, window_start, close, volume, trade_count, ingested_at
               from crypto_raw.bars_1s where window_start > ? and window_start <= ? order by window_start""",
            [start, end],
        )

    def alerts(self, end: datetime, limit: int = 20) -> pd.DataFrame:
        return self._q(
            """select alert_at, symbol, direction, pct_change, ref_price, price, lookback_seconds
               from crypto.stg_alerts where alert_at <= ? order by alert_at desc limit ?""",
            [end, limit],
        )

    def minute_bars(self, symbol: str, start: datetime, end: datetime) -> pd.DataFrame:
        return self._q(
            """select minute_start, open, high, low, close, quote_volume, buy_ratio
               from crypto.fct_bars_1m where symbol = ? and minute_start >= ? and minute_start <= ?
               order by minute_start""",
            [symbol, start, end],
        )

    def candles(self, table: str, symbol: str, bucket_s: int, start: datetime | None, end: datetime) -> pd.DataFrame:
        """OHLCV candles of `bucket_s` seconds from a dbt candle table, or from raw 1-second bars (table='raw')."""
        if table == "raw":
            src = """(select window_start as bucket_start, open, high, low, close, volume, quote_volume
                      from crypto_raw.bars_1s where symbol = $sym and window_start > $start and window_start <= $end
                      qualify row_number() over (partition by window_start order by ingested_at desc) = 1)"""
            where = "true"
        else:
            src = f"crypto.{table}"
            where = "symbol = $sym and bucket_start > $start and bucket_start <= $end"
        sql = f"""
            select make_timestamp(cast(floor(epoch(bucket_start) / $b) * $b * 1000000 as bigint)) as t,
                   arg_min(open, bucket_start) as open, max(high) as high, min(low) as low,
                   arg_max(close, bucket_start) as close, sum(quote_volume) as quote_volume
            from {src} where {where} group by 1 order by 1"""
        params = {"sym": symbol, "b": bucket_s, "start": start or datetime(2000, 1, 1), "end": end}
        return _naive_utc(self._con.execute(sql, params).df())

    def latest_bucket(self, table: str, symbol: str) -> datetime | None:
        row = self._con.execute(f"select max(bucket_start) from crypto.{table} where symbol = ?", [symbol]).fetchone()
        return row[0] if row else None

    def daily(self) -> pd.DataFrame:
        return self._q("select * from crypto.fct_daily_market order by trade_date_myt desc, symbol")

    def health(self) -> pd.DataFrame:
        return self._q("select * from crypto.fct_pipeline_health order by hour_start desc, symbol")

    def last_refresh(self) -> datetime | None:
        """When dbt last rebuilt the tables (the demo database file's time)."""
        return datetime.fromtimestamp(DEMO_DB.stat().st_mtime, UTC).replace(tzinfo=None) if DEMO_DB.exists() else None

    def spike_outcomes(self) -> pd.DataFrame:
        return self._q("select * from crypto.fct_spike_alerts order by alert_at desc")

    def fx_rate(self) -> float | None:
        row = self._con.execute(
            "select myr_per_usd from crypto.stg_fx_usd_myr order by rate_date desc limit 1"
        ).fetchone()
        return row[0] if row else None


class BigQueryBackend:
    mode = "live"

    def __init__(self, project: str, credentials_info: dict | None = None) -> None:
        from google.cloud import bigquery

        creds = None
        if credentials_info:
            from google.oauth2 import service_account

            creds = service_account.Credentials.from_service_account_info(credentials_info)
        self._bq = bigquery
        self._client = bigquery.Client(project=project, credentials=creds)
        self.p = project
        # Safety cap: no single dashboard query may scan more than 2 GB.
        self._max_bytes = 2_000_000_000

    def _q(self, sql: str, params: dict | None = None) -> pd.DataFrame:
        bq = self._bq
        qp = []
        for k, v in (params or {}).items():
            if isinstance(v, datetime):
                qp.append(bq.ScalarQueryParameter(k, "TIMESTAMP", v.replace(tzinfo=UTC)))
            else:
                qp.append(bq.ScalarQueryParameter(k, "INT64" if isinstance(v, int) else "STRING", v))
        cfg = bq.QueryJobConfig(query_parameters=qp, maximum_bytes_billed=self._max_bytes)
        return _naive_utc(self._client.query(sql.replace("{p}", self.p), job_config=cfg).to_dataframe())

    def time_range(self) -> tuple[datetime, datetime]:
        df = self._q(
            """select timestamp_sub(current_timestamp(), interval 1 day) as lo, max(window_start) as hi
               from `{p}.crypto_raw.bars_1s`
               where window_start > timestamp_sub(current_timestamp(), interval 2 hour)"""
        )
        return df.lo[0].to_pydatetime(), df.hi[0].to_pydatetime()  # naive UTC

    def recent_seconds(self, start: datetime, end: datetime) -> pd.DataFrame:
        # Hourly partitions keep this scan to the last hour or two of data.
        return self._q(
            """select symbol, window_start, any_value(close) as close, any_value(volume) as volume,
                      any_value(trade_count) as trade_count, max(ingested_at) as ingested_at
               from `{p}.crypto_raw.bars_1s` where window_start > @start and window_start <= @end
               group by symbol, window_start order by window_start""",
            {"start": start, "end": end},
        )

    def alerts(self, end: datetime, limit: int = 20) -> pd.DataFrame:
        return self._q(
            """select alert_at, symbol, direction, pct_change, ref_price, price, lookback_seconds
               from `{p}.crypto.stg_alerts` where alert_at <= @end order by alert_at desc limit @lim""",
            {"end": end, "lim": limit},
        )

    def minute_bars(self, symbol: str, start: datetime, end: datetime) -> pd.DataFrame:
        return self._q(
            """select minute_start, open, high, low, close, quote_volume, buy_ratio
               from `{p}.crypto.fct_bars_1m`
               where symbol = @sym and minute_start >= @start and minute_start <= @end order by minute_start""",
            {"sym": symbol, "start": start, "end": end},
        )

    def candles(self, table: str, symbol: str, bucket_s: int, start: datetime | None, end: datetime) -> pd.DataFrame:
        """OHLCV candles of `bucket_s` seconds from a dbt candle table, or from raw 1-second bars (table='raw').

        Every query filters on the partition column, so BigQuery only reads the days it needs.
        """
        if table == "raw":
            src = """(select window_start as bucket_start, open, high, low, close, volume, quote_volume
                      from `{p}.crypto_raw.bars_1s`
                      where symbol = @sym and window_start > @start and window_start <= @end
                      qualify row_number() over (partition by window_start order by ingested_at desc) = 1)"""
            where = "true"
        else:
            src = f"`{{p}}.crypto.{table}`"
            where = "symbol = @sym and bucket_start > @start and bucket_start <= @end"
        sql = f"""
            select timestamp_seconds(div(unix_seconds(bucket_start), @b) * @b) as t,
                   array_agg(open order by bucket_start limit 1)[offset(0)] as open,
                   max(high) as high, min(low) as low,
                   array_agg(close order by bucket_start desc limit 1)[offset(0)] as close,
                   sum(quote_volume) as quote_volume
            from {src} where {where} group by 1 order by 1"""
        params = {"sym": symbol, "b": bucket_s, "start": start or datetime(2000, 1, 1), "end": end}
        return self._q(sql, params)

    def latest_bucket(self, table: str, symbol: str) -> datetime | None:
        df = self._q(
            f"""select max(bucket_start) as m from `{{p}}.crypto.{table}`
                where symbol = @sym and bucket_start > timestamp_sub(current_timestamp(), interval 7 day)""",
            {"sym": symbol},
        )
        return None if df.empty or pd.isna(df.m[0]) else df.m[0].to_pydatetime()

    def daily(self) -> pd.DataFrame:
        return self._q(
            """select * from `{p}.crypto.fct_daily_market`
               where trade_date_myt >= date_sub(current_date('Asia/Kuala_Lumpur'), interval 30 day)
               order by trade_date_myt desc, symbol"""
        )

    def health(self) -> pd.DataFrame:
        return self._q(
            """select * from `{p}.crypto.fct_pipeline_health`
               where hour_start >= timestamp_sub(current_timestamp(), interval 2 day)
               order by hour_start desc, symbol"""
        )

    def last_refresh(self) -> datetime | None:
        """When dbt last rebuilt the health table: free table metadata, no query."""
        try:
            return (
                self._client.get_table(f"{self.p}.crypto.fct_pipeline_health")
                .modified.astimezone(UTC)
                .replace(tzinfo=None)
            )
        except Exception:  # noqa: BLE001 - a missing timestamp must never break the page
            return None

    def spike_outcomes(self) -> pd.DataFrame:
        return self._q("select * from `{p}.crypto.fct_spike_alerts` order by alert_at desc limit 200")

    def fx_rate(self) -> float | None:
        df = self._q("select myr_per_usd from `{p}.crypto.stg_fx_usd_myr` order by rate_date desc limit 1")
        return float(df.myr_per_usd[0]) if len(df) else None
