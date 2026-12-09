#!/usr/bin/env bash
# Entry point of the Cloud Run Jobs (Dockerfile.jobs). Runs with the job's own service account;
# GCP_PROJECT is set by Terraform. Usage: run.sh hourly | backfill
set -uo pipefail
cd /app
DBT="dbt --no-use-colors"
ARGS="--project-dir dbt --profiles-dir dbt"

case "${1:-hourly}" in
  hourly)
    # Bank Negara publishes one USD/MYR rate a day, so load it once (10:xx UTC = 18:xx MYT).
    if [ "$(date -u +%H)" = "10" ] || [ "${FORCE_FX:-0}" = "1" ]; then
      python -m cryptostream.fx --days 10 --bigquery || echo "FX load failed; models still build with the last rate"
    fi
    status=0
    $DBT source freshness $ARGS || status=$?          # fails if the stream stopped
    $DBT build $ARGS --exclude "source:*" || status=$?  # build and test every model
    exit $status
    ;;
  backfill)
    # Re-load the last days of official 1-minute candles (fills minutes the stream missed),
    # then rebuild only the candle tables.
    set -e
    python -m cryptostream.backfill --interval 1m --days "${DAYS_1M:-2}" --bigquery
    $DBT build $ARGS -s stg_klines+
    ;;
  *)
    echo "usage: run.sh hourly|backfill" >&2; exit 2
    ;;
esac
