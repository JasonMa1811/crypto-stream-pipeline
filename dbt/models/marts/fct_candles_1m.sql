{{ candle_config('day') }}
-- Best available 1-minute price history for the chart.
-- Exchange candles from the backfill win; our live-stream candles fill the rest.
-- Incremental: re-checks the last 3 days, which covers the daily gap-filling backfill.
{% set since = incremental_lower_bound('bucket_start', 72) %}

with official as (
    select symbol, bucket_start, open, high, low, close, volume, quote_volume, trade_count,
           'backfill' as data_source
    from {{ ref('stg_klines') }}
    where candle_interval = '1m'
    {% if since %}and bucket_start >= {{ since }}{% endif %}
),

live as (
    select symbol, minute_start as bucket_start, open, high, low, close, volume, quote_volume, trade_count,
           'live_stream' as data_source
    from {{ ref('fct_bars_1m') }}
    {% if since %}where minute_start >= {{ since }}{% endif %}
)

{{ merge_candles('official', 'live') }}
