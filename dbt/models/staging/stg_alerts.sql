with ranked as (
    select
        *,
        row_number() over (partition by alert_id order by detected_at) as copy_number
    from {{ source('crypto_raw', 'alerts') }}
)

select
    alert_id,
    source,
    symbol,
    window_start as alert_at,
    detected_at,
    lookback_seconds,
    ref_price,
    price,
    pct_change,
    direction
from ranked
where copy_number = 1
