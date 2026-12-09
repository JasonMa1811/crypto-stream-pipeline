{{ candle_config('year') }}
-- Best available daily price history (UTC days): exchange daily candles, else rolled up from hourly.
{% set since = incremental_lower_bound('bucket_start', 72) %}

with official as (
    select symbol, bucket_start, open, high, low, close, volume, quote_volume, trade_count,
           'backfill' as data_source
    from {{ ref('stg_klines') }}
    where candle_interval = '1d'
    {% if since %}and bucket_start >= {{ since }}{% endif %}
),

derived as (
    {{ rollup_candles(ref('fct_candles_1h'), dbt.date_trunc('day', 'bucket_start'), since) }}
)

{{ merge_candles('official', 'derived') }}
