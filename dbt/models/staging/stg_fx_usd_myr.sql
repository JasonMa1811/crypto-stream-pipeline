-- Bank Negara publishes one rate per business day; keep the latest load per day.
with ranked as (
    select
        *,
        row_number() over (partition by rate_date order by loaded_at desc) as copy_number
    from {{ source('crypto_raw', 'fx_usd_myr') }}
)

select
    rate_date,
    myr_per_usd
from ranked
where copy_number = 1
