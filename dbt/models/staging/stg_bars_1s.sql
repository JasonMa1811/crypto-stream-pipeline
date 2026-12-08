-- One clean row per symbol per second.
-- Pub/Sub can deliver a message more than once, so keep the latest copy.
with ranked as (
    select
        *,
        row_number() over (
            partition by source, symbol, window_start
            order by ingested_at desc
        ) as copy_number,
        count(*) over (partition by source, symbol, window_start) as copies_received
    from {{ source('crypto_raw', 'bars_1s') }}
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
