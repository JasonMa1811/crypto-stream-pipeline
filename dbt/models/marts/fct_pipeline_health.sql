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
--
-- Coverage is measured against the time the stream was actually running in that hour
-- (first to last bar of any coin), so a partial hour, e.g. the hour the stream started,
-- is not reported as missing data. Uptime shows how much of the hour the stream ran.
with deduped as (
    {{ dedup_bars(since=incremental_lower_bound('hour_start', 3)) }}
),

bars as (
    select *, {{ dbt.date_trunc('hour', 'window_start') }} as hour_start
    from deduped
),

stream_time as (
    select
        hour_start,
        {{ seconds_between('min(window_start)', 'max(window_start)') }} + 1 as stream_seconds
    from bars
    group by hour_start
),

per_symbol as (
    select
        source,
        symbol,
        hour_start,
        count(*) as seconds_with_data,
        sum(copies_received) - count(*) as duplicate_rows,
        avg(ingest_lag_seconds) as avg_ingest_lag_seconds,
        {{ percentile('ingest_lag_seconds', 0.95) }} as p95_ingest_lag_seconds,
        max(ingest_lag_seconds) as max_ingest_lag_seconds,
        sum(trade_count) as trades
    from bars
    group by source, symbol, hour_start
)

select
    p.source,
    p.symbol,
    p.hour_start,
    p.seconds_with_data,
    t.stream_seconds,
    p.seconds_with_data / t.stream_seconds * 100 as coverage_pct,
    t.stream_seconds / 3600.0 * 100 as stream_uptime_pct,
    p.duplicate_rows,
    p.avg_ingest_lag_seconds,
    p.p95_ingest_lag_seconds,
    p.max_ingest_lag_seconds,
    p.trades
from per_symbol as p
inner join stream_time as t on p.hour_start = t.hour_start
