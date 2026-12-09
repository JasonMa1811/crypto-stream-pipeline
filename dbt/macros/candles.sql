{#
  Build one candle table from two inputs:
    official: the exchange's own candles at this size (backfill), complete and exact
    derived:  candles rolled up from our finer-grained data (live stream or a smaller size)
  The official candle wins where both exist; derived fills every other bucket.
  Both inputs must have: symbol, bucket_start, open, high, low, close, volume,
  quote_volume, trade_count, data_source.
#}
{% macro merge_candles(official, derived) %}
select o.* from {{ official }} as o
union all
select d.*
from {{ derived }} as d
left join {{ official }} as o2
    on d.symbol = o2.symbol and d.bucket_start = o2.bucket_start
where o2.symbol is null
{% endmacro %}

{# Roll finer candles up to a coarser bucket. `bucket_expr` truncates bucket_start. #}
{% macro rollup_candles(relation, bucket_expr, since=none) %}
select
    symbol,
    {{ bucket_expr }} as bucket_start,
    {{ first_by('open', 'bucket_start') }} as open,
    max(high) as high,
    min(low) as low,
    {{ last_by('close', 'bucket_start') }} as close,
    sum(volume) as volume,
    sum(quote_volume) as quote_volume,
    sum(trade_count) as trade_count,
    case when min(data_source) = max(data_source) then min(data_source) else 'mixed' end as data_source
from {{ relation }}
{% if since %}where bucket_start >= {{ since }}{% endif %}
group by symbol, {{ bucket_expr }}
{% endmacro %}

{% macro candle_config(granularity) %}
  {{ config(
      materialized='incremental',
      unique_key=['symbol', 'bucket_start'],
      incremental_strategy='merge' if target.type == 'bigquery' else 'delete+insert',
      partition_by={'field': 'bucket_start', 'data_type': 'timestamp', 'granularity': granularity},
      cluster_by=['symbol'],
      on_schema_change='append_new_columns'
  ) }}
{% endmacro %}
