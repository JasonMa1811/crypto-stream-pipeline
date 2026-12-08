{{
  config(
    materialized='incremental',
    unique_key=['source', 'symbol', 'minute_start'],
    incremental_strategy='merge' if target.type == 'bigquery' else 'delete+insert',
    partition_by={'field': 'minute_start', 'data_type': 'timestamp', 'granularity': 'day'},
    cluster_by=['symbol'],
    on_schema_change='append_new_columns'
  )
}}

-- 1-minute candles built from 1-second bars.
-- Each run re-processes the last 3 hours so late or re-delivered rows are picked up.
with seconds as (
    select
        *,
        {{ dbt.date_trunc('minute', 'window_start') }} as minute_start
    from {{ ref('stg_bars_1s') }}
    {% if is_incremental() %}
    where window_start >= {{ dbt.dateadd('hour', -3, '(select max(minute_start) from ' ~ this ~ ')') }}
    {% endif %}
)

select
    source,
    symbol,
    minute_start,
    {{ first_by('open', 'window_start') }} as open,
    max(high) as high,
    min(low) as low,
    {{ last_by('close', 'window_start') }} as close,
    sum(volume) as volume,
    sum(quote_volume) as quote_volume,
    sum(buy_volume) as buy_volume,
    sum(trade_count) as trade_count,
    count(*) as seconds_with_trades,
    sum(quote_volume) / nullif(sum(volume), 0) as vwap,
    sum(buy_volume) / nullif(sum(volume), 0) as buy_ratio
from seconds
group by source, symbol, minute_start
