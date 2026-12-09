# Real-time crypto market pipeline

[![ci](https://github.com/JasonMa1811/crypto-stream-pipeline/actions/workflows/ci.yml/badge.svg)](https://github.com/JasonMa1811/crypto-stream-pipeline/actions/workflows/ci.yml)

A streaming data pipeline that reads **every live trade** for five coins (BTC, ETH, SOL, BNB, XRP), turns them into
**1-second price bars**, flags **sudden price spikes within seconds**, and lands everything in **BigQuery** for a
**live dashboard**. Prices are also shown in **ringgit**, using Bank Negara Malaysia's daily USD/MYR rate.

It runs on GCP for about **US$0–3 a month** (see [Cost](#cost)), and anyone can run the full pipeline locally in
**demo mode with no cloud account or keys**.

![Dashboard](docs/dashboard.png)

Browse history like a trading app: drag left to go back in time and scroll to zoom out. Bars grow by themselves from 1 second to minutes, hours, days and weeks, and only the visible window is queried.

![Price history](docs/history.png)

## Architecture

```mermaid
flowchart LR
    subgraph Sources
        B[Binance trade stream<br/>WebSocket, ~35 trades/s]
        F[Bank Negara<br/>USD/MYR API, daily]
    end
    subgraph "Stream reader (Python, e2-micro VM)"
        W[Event-time 1s windows<br/>+ watermark] --> D[Spike detector<br/>60s move > threshold]
    end
    B --> W
    W -- 1s bars --> T1[(Pub/Sub<br/>crypto-bars-1s)]
    D -- alerts --> T2[(Pub/Sub<br/>crypto-alerts)]
    T1 -- BigQuery subscription --> R[(BigQuery<br/>crypto_raw)]
    T2 -- BigQuery subscription --> R
    T1 -. rejected rows .-> DL[(Dead-letter topic)]
    CS[Cloud Scheduler] -- "37 * * * *" --> J[Cloud Run Job<br/>dbt + FX loader]
    F --> J
    J -- dbt, hourly --> M[(BigQuery<br/>crypto marts)]
    R --> J
    R -- last 15 min --> S[Streamlit dashboard]
    M --> S
```

| Step | What happens | Tech |
|---|---|---|
| Ingest | Keeps a WebSocket open to Binance's public trade stream; reconnects with backoff, restarts if the feed goes quiet | Python `asyncio`, `websockets` |
| Stream processing | Groups trades into 1-second OHLCV bars by **event time**; a 2-second watermark lets slightly late trades land in the right bar; resent trades are dropped by trade id | `src/cryptostream/windowing.py` |
| Real-time alerts | Compares each bar with the price 60 seconds earlier; raises an alert if the move is bigger than the threshold (with a cooldown) | `src/cryptostream/detector.py` |
| Transport | Bars and alerts are published as JSON to Pub/Sub, batched for up to 1 second | Pub/Sub |
| Load | Pub/Sub **BigQuery subscriptions** write messages straight into partitioned tables, with no extra code; bad messages go to a dead-letter topic | Pub/Sub → BigQuery |
| Transform | dbt dedupes (Pub/Sub delivers at least once), builds 1-minute candles incrementally, daily summaries in USD and MYR, alert outcomes, and pipeline-health stats | dbt |
| History | A scrollable chart (TradingView Lightweight Charts in a small Streamlit component). When you drag or zoom, it asks Python for that time window; Python picks the bar size that keeps under 900 bars on screen and reads it from the cheapest table: raw 1-second bars for seconds, dbt candle tables for minutes, hours and days. Range buttons are shortcuts. Older history is backfilled from Binance's public candle API | Streamlit, Lightweight Charts, dbt |
| Serve | Live prices refresh every 15 seconds (shared cache, auto-pause after 20 minutes); history, alerts and health tabs read the dbt marts | Streamlit |
| Orchestration | Cloud Scheduler starts two Cloud Run Jobs: dbt every hour, and a daily top-up of official 1-minute candles. Each job runs as its own service account that can only touch the two crypto datasets | Cloud Scheduler, Cloud Run Jobs |
| Infra | Everything in GCP is created by Terraform and deployed by GitHub Actions with a keyless login | Terraform, GitHub Actions |

## Run the demo (no keys needed)

The demo replays a **real 30-minute recording** of Binance trades through the exact same stream code, writes to a
local DuckDB file instead of BigQuery, then runs every dbt model and test on it.

```bash
git clone https://github.com/JasonMa1811/crypto-stream-pipeline && cd crypto-stream-pipeline
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python demo/build_demo.py          # replay -> DuckDB -> dbt build (all tests)
streamlit run dashboard/app.py     # opens the dashboard in demo mode
```

You can also watch the live stream in your terminal, no cloud needed:

```bash
PYTHONPATH=src python -m cryptostream --source binance --sink stdout
```

## Data model

| Table | Grain | Notes |
|---|---|---|
| `crypto_raw.bars_1s` | symbol × second | Written by Pub/Sub. Hourly partitions, deleted after 60 days, clustered by symbol |
| `crypto_raw.alerts` | alert | Written by Pub/Sub |
| `crypto_raw.fx_usd_myr` | day | Bank Negara middle rate (average of buy and sell when the middle rate is missing) |
| `crypto.stg_bars_1s` | symbol × second | Deduplicated; adds ingest delay |
| `crypto.fct_bars_1m` | symbol × minute | Incremental merge; re-processes the last 3 hours to catch late rows |
| `crypto.fct_daily_market` | symbol × day (Malaysia time) | Open/close, change, volatility, volume in USD and **MYR**, alert count, coverage |
| `crypto.fct_spike_alerts` | alert | Did the move keep going or reverse in the next 15 minutes? |
| `crypto.fct_pipeline_health` | symbol × hour | Coverage, p95 ingest delay, duplicates removed |
| `crypto.dim_symbol` | symbol | From a dbt seed |
| `crypto_raw.klines` | interval × symbol × candle | Backfilled exchange candles (1m 30 days, 1h 1 year, 1d 5 years), refreshed daily for the last 2 days |
| `crypto.fct_candles_1m` / `_1h` / `_1d` | symbol × bucket | Best available price history for the chart. The exchange's own candle wins where it exists, the live stream fills the rest; `data_source` says which (`backfill`, `live_stream`, `mixed`). Never expire |

## Data quality

- **28 dbt tests**: uniqueness of each grain, OHLC sanity (`high` is the top, `low` the bottom), value ranges,
  accepted values, relationships to `dim_symbol`, and FX rate bounds.
- **Source freshness**: the hourly dbt job fails if no new bar has arrived in 60 minutes.
- **Stalled-stream alert**: a Cloud Monitoring policy fires if Pub/Sub gets no messages for 10 minutes.
- **Dead-letter topic**: rows BigQuery rejects are kept for 7 days instead of being lost.
- **Pipeline-health mart**: stream uptime, coverage (seconds with trades out of the seconds the stream was running),
  ingest delay and duplicate counts per hour, shown on the dashboard. A deploy restarts the reader VM, which shows up
  as a 1–2 minute gap; the live chart draws gaps as breaks instead of joining them with a straight line.
- **CI on every pull request**: lint (ruff), 26 unit tests, a full end-to-end demo build with all dbt tests, a
  dashboard smoke test, `terraform validate`, and a Docker build that replays sample data.

## Design decisions

**Why process in the reader, not Dataflow?** Dataflow is the textbook choice, but its smallest always-on streaming job
costs roughly US$50+ a month. At ~35 trades a second, one small Python process handles the load easily. The reader
still does real stream processing (event-time windows, watermarks, dedupe, stateful alerts), and the windowing code
is small and fully unit-tested. If volume grew 100x, the same logic would move to Dataflow or Flink.

**Why 1-second bars instead of raw trades in BigQuery?** Sending every raw trade (~3 million a day) through
Pub/Sub would be about 27 GB a month of publish plus delivery, well over the free 10 GB. 1-second bars are about
8 GB a month (5 coins × 86,400 seconds × ~310 bytes, counted twice), keep all the price detail a dashboard needs,
and make every dashboard query smaller.

**Why a BigQuery subscription?** It writes Pub/Sub messages straight into BigQuery using the Storage Write API, with
no consumer service to run or pay for. The trade-off is at-least-once delivery, which dbt handles with a dedupe step.

**Why separate candle tables for history?** Raw 1-second data is deleted after 60 days to stay in the free tier,
and scanning it for a one-year chart would be wasteful. The 1-minute, hourly and daily candle tables are tiny,
partitioned, never expire, and each chart range reads the coarsest table that still looks sharp, so even "All"
scans only a few MB. The newest few minutes come from raw bars, so charts stay current between hourly dbt runs.

**Why let backfilled exchange candles win over live ones?** The exchange's own 1-minute candle is complete by
definition, while the live stream can miss a minute (for example during a deploy restart). A daily backfill of the
last 2 days repairs those gaps, and the `data_source` column keeps it transparent which rows came from where.

**Why hourly partitions?** The live dashboard only reads the last 15 minutes. Hourly partitions keep each refresh to
a few MB instead of scanning a whole day.

**Why event time and a watermark?** Trades can arrive out of order or a little late. Grouping by the exchange's trade
time (not arrival time) and waiting 2 seconds before closing a window makes every bar correct, and late trades are
counted rather than silently put in the wrong bar.

**Why a VM and not Cloud Run?** The reader keeps a WebSocket open 24/7. An always-on Cloud Run instance costs money,
while one e2-micro VM is in GCP's free tier. The VM runs Container-Optimized OS and pulls the image on boot, so a
deploy is just "push image, restart VM".

**Why no service account key for GitHub Actions?** A key file is a password that never expires; if it leaks (in a
screenshot, a log, a fork) anyone can use it until someone notices. Instead, each workflow run gets a signed ID token
from GitHub, and Google swaps it for a login that lasts one hour, only for this repo
([Workload Identity Federation](docs/keyless-login.md)). Only the Streamlit dashboard still has a key, because
Streamlit Community Cloud can't do this, and that account can only read data.

**Why Cloud Scheduler instead of a GitHub Actions cron?** GitHub's scheduled workflows are best-effort: they can
start late or be skipped, and for this repo they never fired at all. Cloud Scheduler is built to fire on time, and
it retries. The job runs inside GCP, so no login has to be passed in. GitHub keeps the dbt and backfill workflows
as manual buttons. How it fits together: [docs/scheduling.md](docs/scheduling.md).

**Why does the same dbt project run on DuckDB?** A few small macros (`first_by`, `last_by`, etc.) hide the dialect
differences, so CI and the demo run every model and test locally without a cloud account.

## Cost

Estimated monthly usage against GCP's [free tier](https://cloud.google.com/free/docs/free-cloud-features):

| Service | Usage | Free tier | Cost |
|---|---|---|---|
| Compute Engine e2-micro (us-central1) | 1 VM, 10 GB standard disk | 1 VM, 30 GB | $0 |
| External IP for the VM | 1 address | not included | about $3 |
| Pub/Sub | up to ~8 GB (publish + delivery) | 10 GB | $0 |
| BigQuery storage | ~3 GB (60-day retention) | 10 GB | $0 |
| BigQuery queries | dbt hourly + dashboard | 1 TB | $0 |
| Cloud Run Jobs | ~720 hourly + 30 daily runs, ~2 min each at 1 vCPU | 180,000 vCPU-s, 360,000 GiB-s | $0 |
| Cloud Scheduler | 2 jobs | 3 jobs | $0 |
| Artifact Registry | 2 versions each of 2 images, ~0.4–0.6 GB | 0.5 GB | $0 to a few cents |

Every BigQuery query from dbt and the dashboard has a bytes-billed cap, so a bad query fails instead of costing money.

## Go live on GCP

You need a GCP project with billing turned on (usage stays in the free tier).

1. Open [Cloud Shell](https://shell.cloud.google.com) and run (replace `YOUR_PROJECT_ID`):
   ```bash
   curl -sL https://raw.githubusercontent.com/JasonMa1811/crypto-stream-pipeline/main/scripts/setup_gcp.sh | bash -s -- YOUR_PROJECT_ID
   ```
   GitHub Actions logs in **without a key** (Workload Identity Federation), so there is no GitHub secret to paste.
   If you forked the repo, change the repo name and owner id in `scripts/setup_wif.sh`, `infra/terraform/wif.tf`
   and `.github/actions/gcp-login/action.yml` first. How it works: [docs/keyless-login.md](docs/keyless-login.md).
2. Run the **deploy** workflow (Actions tab → deploy → Run workflow). Terraform creates everything and the stream starts.
3. Run the **backfill** workflow once to load past candles (1-minute for 30 days, hourly for a year, daily for 5 years).
4. Optional: deploy `dashboard/app.py` on [Streamlit Community Cloud](https://share.streamlit.io) and paste the
   block the script printed into the app's **Secrets**. Without secrets, the app runs in demo mode.

## Repository layout

```
src/cryptostream/   stream reader: sources, windowing, spike detector, sinks, FX loader
dbt/                dbt project (BigQuery in prod, DuckDB in demo/CI)
dashboard/          Streamlit app (live from BigQuery or demo from DuckDB)
infra/terraform/    Pub/Sub, BigQuery, VM, IAM, monitoring
demo/               builds the no-keys demo
data/sample/        real recorded trades and FX rates for the demo
scripts/            one-time GCP setup, sample recorder
tests/              unit and end-to-end tests
```

## Data sources

- Trades: [Binance public market data](https://developers.binance.com/docs/binance-spot-api-docs/faqs/market_data_only) (no API key). Coinbase's public feed is a built-in fallback (`SOURCE=coinbase`).
- FX: [Bank Negara Malaysia Open API](https://apikijangportal.bnm.gov.my/).
- USDT is treated as US$1.

Not financial advice. Built as a data engineering portfolio project.

## License

MIT
