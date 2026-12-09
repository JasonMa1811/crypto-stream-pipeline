{{
  config(
    materialized='incremental',
    unique_key=['source', 'symbol', 'hour_start'],
    incremental_strategy='merge' if target.type == 'bigquery' else 'delete+insert',
    partition_by={'field': 'hour_start', 'data_type': 'timestamp', 'granularity': 'day'},
    on_schema_change='append_new_columns'
  )
}}

-- Hourly data-quality view of the stream itself: how complete, how fast, how many duplicates.
-- Incremental (last 3 hours re-processed) so each hourly run scans only recent partitions.
with deduped as (
    {{ dedup_bars(since=incremental_lower_bound('hour_start', 3)) }}
)

select
    source,
    symbol,
    {{ dbt.date_trunc('hour', 'window_start') }} as hour_start,
    count(*) as seconds_with_data,
    count(*) / 3600.0 * 100 as coverage_pct,
    sum(copies_received) - count(*) as duplicate_rows,
    avg(ingest_lag_seconds) as avg_ingest_lag_seconds,
    {{ percentile('ingest_lag_seconds', 0.95) }} as p95_ingest_lag_seconds,
    max(ingest_lag_seconds) as max_ingest_lag_seconds,
    sum(trade_count) as trades
from deduped
group by 1, 2, 3
