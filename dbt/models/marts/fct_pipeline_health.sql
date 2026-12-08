-- Hourly data-quality view of the stream itself: how complete, how fast, how many duplicates.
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
from {{ ref('stg_bars_1s') }}
group by 1, 2, 3
