{#
  Pub/Sub delivers at least once, so the raw table can hold the same bar twice.
  Keep the latest copy per (source, symbol, window_start). The optional filter is applied
  BEFORE the window function so BigQuery only scans the partitions it needs.
#}
{% macro dedup_bars(since=none) %}
with ranked as (
    select
        *,
        row_number() over (
            partition by source, symbol, window_start
            order by ingested_at desc
        ) as copy_number,
        count(*) over (partition by source, symbol, window_start) as copies_received
    from {{ source('crypto_raw', 'bars_1s') }}
    {% if since %}where window_start >= {{ since }}{% endif %}
)

select
    source,
    symbol,
    window_start,
    open,
    high,
    low,
    close,
    volume,
    quote_volume,
    buy_volume,
    trade_count,
    ingested_at,
    {{ seconds_between('window_start', 'ingested_at') }} as ingest_lag_seconds,
    copies_received
from ranked
where copy_number = 1
{% endmacro %}
