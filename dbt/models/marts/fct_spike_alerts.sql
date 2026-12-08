-- Alerts with what happened next: did the move keep going or reverse within 15 minutes?
with alerts as (
    select * from {{ ref('stg_alerts') }}
),

after_15m as (
    select
        a.alert_id,
        {{ last_by('m.close', 'm.minute_start') }} as price_15m_later
    from alerts as a
    inner join {{ ref('fct_bars_1m') }} as m
        on m.symbol = a.symbol
        and m.minute_start > a.alert_at
        and m.minute_start <= {{ dbt.dateadd('minute', 15, 'a.alert_at') }}
    group by a.alert_id
)

select
    a.alert_id,
    a.symbol,
    s.asset_name,
    a.alert_at,
    {{ seconds_between('a.alert_at', 'a.detected_at') }} as detection_delay_seconds,
    a.direction,
    a.lookback_seconds,
    a.ref_price,
    a.price,
    a.pct_change,
    f.price_15m_later,
    (f.price_15m_later - a.price) / a.price * 100 as pct_change_next_15m,
    case
        when f.price_15m_later is null then 'not enough data'
        when (a.direction = 'up') = (f.price_15m_later > a.price) then 'kept going'
        else 'reversed'
    end as outcome
from alerts as a
left join after_15m as f on a.alert_id = f.alert_id
left join {{ ref('dim_symbol') }} as s on a.symbol = s.symbol
