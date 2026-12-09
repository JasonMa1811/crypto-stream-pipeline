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
  cast({{ ts_add('hour', 8, ts) }} as date)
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

{# Add an interval to a TIMESTAMP and keep it a TIMESTAMP (dbt.dateadd returns DATETIME on BigQuery). #}
{% macro ts_add(unit, amount, ts) -%}
  {{ return(adapter.dispatch('ts_add')(unit, amount, ts)) }}
{%- endmacro %}
{% macro bigquery__ts_add(unit, amount, ts) -%}
  timestamp_add({{ ts }}, interval {{ amount }} {{ unit }})
{%- endmacro %}
{% macro default__ts_add(unit, amount, ts) -%}
  ({{ ts }} + interval ({{ amount }}) {{ unit }})
{%- endmacro %}

{# A timestamp literal from a Python value returned by run_query. #}
{% macro ts_literal(value) -%}
  timestamp '{{ value }}'
{%- endmacro %}

{#
  Lower bound for incremental models: the newest value already in the table minus a lookback.
  Read with a separate query and pasted in as a literal, so BigQuery can prune partitions
  (a subquery in the WHERE clause would scan the whole source every run).
#}
{% macro incremental_lower_bound(column, lookback_hours) -%}
  {%- if execute and is_incremental() -%}
    {%- set result = run_query('select max(' ~ column ~ ') from ' ~ this) -%}
    {%- set max_value = result.columns[0].values()[0] -%}
    {%- if max_value is not none -%}
      {{ ts_add('hour', -lookback_hours, ts_literal(max_value)) }}
    {%- endif -%}
  {%- endif -%}
{%- endmacro %}

