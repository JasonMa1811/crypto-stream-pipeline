-- One row per coin per Malaysian calendar day, with prices in USD and ringgit.
-- USDT is treated as 1 USD.
with minutes as (
    select
        *,
        {{ myt_date('minute_start') }} as trade_date_myt,
        ln(close / lag(close) over (partition by source, symbol order by minute_start)) as log_return_1m
    from {{ ref('fct_bars_1m') }}
),

daily as (
    select
        source,
        symbol,
        trade_date_myt,
        {{ first_by('open', 'minute_start') }} as open_usd,
        max(high) as high_usd,
        min(low) as low_usd,
        {{ last_by('close', 'minute_start') }} as close_usd,
        sum(quote_volume) as volume_usd,
        sum(trade_count) as trade_count,
        count(*) as minutes_with_data,
        -- Daily volatility from 1-minute returns, scaled to a full day (1,440 minutes).
        stddev_samp(log_return_1m) * sqrt(1440) * 100 as volatility_pct
    from minutes
    group by source, symbol, trade_date_myt
),

-- Minutes the stream was running that day (first to last bar of any coin).
stream_time as (
    select
        trade_date_myt,
        {{ seconds_between('min(minute_start)', 'max(minute_start)') }} / 60 + 1 as stream_minutes
    from minutes
    group by trade_date_myt
),

alerts as (
    select symbol, {{ myt_date('alert_at') }} as trade_date_myt, count(*) as spike_alerts
    from {{ ref('stg_alerts') }}
    group by 1, 2
),

-- Use the latest Bank Negara rate on or before each day (weekends reuse Friday's rate).
fx as (
    select
        d.symbol,
        d.trade_date_myt,
        f.myr_per_usd,
        row_number() over (partition by d.source, d.symbol, d.trade_date_myt order by f.rate_date desc) as rn
    from daily as d
    inner join {{ ref('stg_fx_usd_myr') }} as f
        on f.rate_date <= d.trade_date_myt
)

select
    d.source,
    d.symbol,
    s.asset_name,
    d.trade_date_myt,
    d.open_usd,
    d.high_usd,
    d.low_usd,
    d.close_usd,
    (d.close_usd - d.open_usd) / d.open_usd * 100 as change_pct,
    d.volume_usd,
    d.trade_count,
    d.minutes_with_data,
    d.minutes_with_data / t.stream_minutes * 100 as coverage_pct,
    t.stream_minutes / 1440.0 * 100 as stream_uptime_pct,
    d.volatility_pct,
    coalesce(a.spike_alerts, 0) as spike_alerts,
    fx.myr_per_usd,
    d.close_usd * fx.myr_per_usd as close_myr,
    d.volume_usd * fx.myr_per_usd as volume_myr
from daily as d
inner join stream_time as t on d.trade_date_myt = t.trade_date_myt
left join {{ ref('dim_symbol') }} as s on d.symbol = s.symbol
left join alerts as a on d.symbol = a.symbol and d.trade_date_myt = a.trade_date_myt
left join fx on d.symbol = fx.symbol and d.trade_date_myt = fx.trade_date_myt and fx.rn = 1
