{# Small helpers so the same models run on BigQuery (prod) and DuckDB (demo/CI). #}

{% macro first_by(value, order_by) -%}
  {{ return(adapter.dispatch('first_by')(value, order_by)) }}
{%- endmacro %}
{% macro bigquery__first_by(value, order_by) -%}
  array_agg({{ value }} order by {{ order_by }} asc limit 1)[offset(0)]
{%- endmacro %}
{% macro default__first_by(value, order_by) -%}
  arg_min({{ value }}, {{ order_by }})
{%- endmacro %}

{% macro last_by(value, order_by) -%}
  {{ return(adapter.dispatch('last_by')(value, order_by)) }}
{%- endmacro %}
{% macro bigquery__last_by(value, order_by) -%}
  array_agg({{ value }} order by {{ order_by }} desc limit 1)[offset(0)]
{%- endmacro %}
{% macro default__last_by(value, order_by) -%}
  arg_max({{ value }}, {{ order_by }})
{%- endmacro %}

{% macro seconds_between(start_ts, end_ts) -%}
  {{ return(adapter.dispatch('seconds_between')(start_ts, end_ts)) }}
{%- endmacro %}
{% macro bigquery__seconds_between(start_ts, end_ts) -%}
  timestamp_diff({{ end_ts }}, {{ start_ts }}, millisecond) / 1000.0
{%- endmacro %}
{% macro default__seconds_between(start_ts, end_ts) -%}
  date_diff('millisecond', {{ start_ts }}, {{ end_ts }}) / 1000.0
{%- endmacro %}

{# Malaysia is UTC+8 all year (no daylight saving). #}
{% macro myt_date(ts) -%}
  cast({{ dbt.dateadd('hour', 8, ts) }} as date)
{%- endmacro %}

{% macro percentile(value, fraction) -%}
  {{ return(adapter.dispatch('percentile')(value, fraction)) }}
{%- endmacro %}
{% macro bigquery__percentile(value, fraction) -%}
  approx_quantiles({{ value }}, 100)[offset({{ (fraction * 100) | int }})]
{%- endmacro %}
{% macro default__percentile(value, fraction) -%}
  quantile_cont({{ value }}, {{ fraction }})
{%- endmacro %}
