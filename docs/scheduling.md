# Running dbt on a schedule: Cloud Scheduler + Cloud Run Jobs

Every hour, dbt rebuilds the tables behind the dashboard (candles, daily summary, alerts, pipeline health).
This page explains what runs it, in plain words, and ends with two things to try yourself.

## 1. Why we moved off GitHub's timer

The first version used a GitHub Actions `schedule:` (cron). GitHub says scheduled runs are
*best effort*: they can start late, or be skipped when GitHub is busy. For this repo they **never fired once**,
and the dashboard froze at 11 AM. A data pipeline needs an alarm clock that actually rings.

## 2. The two pieces

**Cloud Scheduler is the alarm clock.** You give it a cron schedule (`37 * * * *` means minute 37 of every hour)
and something to do when it rings. Here it sends one web request: "start this job". It does nothing else.
If the request fails, it tries again.

**A Cloud Run Job is a container that runs once and then stops.** Think of it as "run this script on a
computer Google lends me for two minutes". You pay only while it runs, and the free tier covers this project.
Our container (built from `Dockerfile.jobs`) holds dbt, the models in `dbt/`, and the FX and candle loaders.
What it runs is in `scripts/jobs/run.sh`.

```
Cloud Scheduler ──(minute 37, every hour)──▶ Cloud Run Job "crypto-dbt-hourly"
                                                 ├─ (18:xx MYT only) load today's USD/MYR rate
                                                 ├─ dbt source freshness   ← fails if the stream stopped
                                                 └─ dbt build              ← every model + every test
Cloud Scheduler ──(02:23 UTC, daily)───────▶ Cloud Run Job "crypto-backfill-daily"
                                                 ├─ reload last 2 days of official 1-minute candles
                                                 └─ dbt build -s stg_klines+
```

### Comparing it with things you know

| You may know | Here |
|---|---|
| A cron line on a Linux server | Cloud Scheduler (with no server to keep running) |
| Airflow DAG with a `schedule_interval` | Cloud Scheduler is the schedule; the job is a single-task DAG |
| An Airflow task that runs a container (KubernetesPodOperator) | Cloud Run Job |
| BigQuery *scheduled query* | Same idea, but it can run any code (dbt, Python), not just one SQL statement |
| `EXEC my_procedure` at 2 AM in SQL Agent | Cloud Scheduler + Cloud Run Job |

Airflow (Cloud Composer) would also work, but its smallest setup costs hundreds of dollars a month.
For two jobs, a scheduler and a container are enough.

## 3. Who is allowed to do what

Each piece has its own service account (a "robot user"), with only the permissions it needs:

| Account | Can do | Can't do |
|---|---|---|
| `crypto-scheduler` | Start these two jobs (`roles/run.invoker` on each job) | Read any data |
| `crypto-dbt` | Run BigQuery queries, read and write the two crypto datasets | Touch anything else in the project |
| `crypto-deployer` (GitHub, keyless) | Deploy the image and Terraform changes | — |

It's the same idea as giving a SQL login `GRANT SELECT, INSERT ON crypto.*` instead of making it a DBA.

The job runs **inside** Google Cloud, so it logs in as `crypto-dbt` automatically. No key or token is passed in.

## 4. How a code change reaches the job

1. You merge a change to `dbt/` (or the loaders) into `main`.
2. The **deploy** workflow builds a new jobs image and Terraform points both jobs at it.
3. The next run, at minute 37, uses the new code.

The image tag is the last commit that changed the job's files. So a dbt-only change rebuilds only the jobs image,
and leaves the live stream reader alone (no restart, no gap).

The GitHub **dbt** and **backfill** workflows still exist, but only as manual buttons. Use them for a
`full_refresh` or a big history load.

## 5. Try it yourself

You need [Cloud Shell](https://shell.cloud.google.com) with project `my-data-jobs`. Each step is one command.

**Exercise 1: run the job by hand and watch it.**

```bash
gcloud run jobs execute crypto-dbt-hourly --region us-central1 --wait
```

`--wait` keeps the terminal open until the job finishes (about 2 minutes). It should end with
"Execution [...] has successfully completed". This is exactly what Cloud Scheduler does every hour.

**Exercise 2: read what dbt printed.**

```bash
gcloud logging read 'resource.type="cloud_run_job" AND resource.labels.job_name="crypto-dbt-hourly"' \
  --limit 40 --format 'value(textPayload)' --freshness 1h
```

Look for dbt's last line, `Done. PASS=... WARN=0 ERROR=0`. Logs show the newest line first.
In the console, the same logs are under Cloud Run → Jobs → crypto-dbt-hourly → Logs.

**Bonus: see the alarm clocks.**

```bash
gcloud scheduler jobs list --location us-central1
```

You'll see `crypto-hourly` and `crypto-backfill`, each with its schedule and when it last ran.
`gcloud scheduler jobs pause crypto-hourly --location us-central1` stops it, and `resume` starts it again.

## 6. When it breaks

| Symptom | Where to look |
|---|---|
| Dashboard says "last rebuilt N hours ago" | `gcloud scheduler jobs list` (is it paused? when did it last run?), then the job's executions in the console |
| Job failed | Exercise 2's log command. A failing **source freshness** check means the stream reader stopped. A failing **test** means dbt found bad data |
| `PERMISSION_DENIED` in the logs | The `crypto-dbt` account is missing a role (see `infra/terraform/jobs.tf`) |
| A dbt change didn't show up | Did the **deploy** workflow run after the merge? Is the job's image tag the new commit? |
