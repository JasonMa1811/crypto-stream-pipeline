-- Backfilled exchange candles, one row per interval/symbol/open time (latest load wins).
with ranked as (
    select
        *,
        row_number() over (partition by candle_interval, symbol, open_time order by loaded_at desc) as copy_number
    from {{ source('crypto_raw', 'klines') }}
)

select
    data_source,
    candle_interval,
    symbol,
    open_time as bucket_start,
    open,
    high,
    low,
    close,
    volume,
    quote_volume,
    buy_volume,
    trade_count
from ranked
where copy_number = 1
