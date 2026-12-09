{{ candle_config('month') }}
-- Best available hourly price history: exchange hourly candles, else rolled up from 1-minute candles.
{% set since = incremental_lower_bound('bucket_start', 72) %}

with official as (
    select symbol, bucket_start, open, high, low, close, volume, quote_volume, trade_count,
           'backfill' as data_source
    from {{ ref('stg_klines') }}
    where candle_interval = '1h'
    {% if since %}and bucket_start >= {{ since }}{% endif %}
),

derived as (
    {{ rollup_candles(ref('fct_candles_1m'), dbt.date_trunc('hour', 'bucket_start'), since) }}
)

{{ merge_candles('official', 'derived') }}
