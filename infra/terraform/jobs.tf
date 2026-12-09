# ---------------- Scheduled jobs: Cloud Scheduler -> Cloud Run Jobs ----------------
# Plain-English version: docs/scheduling.md
#
#   Cloud Scheduler (an alarm clock)  --HTTP "run" call-->  Cloud Run Job (a container that runs once and exits)
#        "37 * * * *"                                          crypto-dbt-hourly:    dbt source freshness + dbt build
#        "23 2 * * *"                                          crypto-backfill-daily: reload 2 days of 1m candles
#
# Free tier: Cloud Scheduler gives 3 jobs per billing account; Cloud Run Jobs give 180,000 vCPU-seconds
# a month. ~720 hourly runs of ~2 minutes use about 90,000.

locals {
  jobs_region = local.ar_region # same region as the image registry, so pulling the image is free
}

resource "google_project_service" "jobs" {
  for_each           = toset(["run.googleapis.com", "cloudscheduler.googleapis.com"])
  service            = each.value
  disable_on_destroy = false
}

# The deploy account needs to manage these two services. It already administers project IAM,
# so it grants them to itself here (applied first in the deploy workflow).
resource "google_project_iam_member" "deployer_jobs" {
  for_each = toset(["roles/run.admin", "roles/cloudscheduler.admin"])
  project  = var.project_id
  role     = each.value
  member   = "serviceAccount:${local.deployer_sa_email}"
}

# ---- Who the jobs run as: only what dbt and the loaders need ----
resource "google_service_account" "dbt" {
  account_id   = "crypto-dbt"
  display_name = "Scheduled dbt and loader jobs (crypto-stream-pipeline)"
}

resource "google_project_iam_member" "dbt_jobs" {
  project = var.project_id
  role    = "roles/bigquery.jobUser" # run queries
  member  = "serviceAccount:${google_service_account.dbt.email}"
}

resource "google_bigquery_dataset_iam_member" "dbt_raw" {
  dataset_id = google_bigquery_dataset.raw.dataset_id # read the stream, load FX and candles
  role       = "roles/bigquery.dataEditor"
  member     = "serviceAccount:${google_service_account.dbt.email}"
}

resource "google_bigquery_dataset_iam_member" "dbt_marts" {
  dataset_id = google_bigquery_dataset.marts.dataset_id # build the dbt models
  role       = "roles/bigquery.dataEditor"
  member     = "serviceAccount:${google_service_account.dbt.email}"
}

# ---- The jobs ----
resource "google_cloud_run_v2_job" "dbt_hourly" {
  name                = "crypto-dbt-hourly"
  location            = local.jobs_region
  deletion_protection = false

  template {
    template {
      service_account = google_service_account.dbt.email
      timeout         = "900s"
      max_retries     = 1
      containers {
        image = var.jobs_image
        args  = ["hourly"]
        env {
          name  = "GCP_PROJECT"
          value = var.project_id
        }
        resources {
          limits = { cpu = "1", memory = "1Gi" }
        }
      }
    }
  }
  depends_on = [google_project_service.jobs, google_project_iam_member.deployer_jobs]
}

resource "google_cloud_run_v2_job" "backfill_daily" {
  name                = "crypto-backfill-daily"
  location            = local.jobs_region
  deletion_protection = false

  template {
    template {
      service_account = google_service_account.dbt.email
      timeout         = "1200s"
      max_retries     = 1
      containers {
        image = var.jobs_image
        args  = ["backfill"]
        env {
          name  = "GCP_PROJECT"
          value = var.project_id
        }
        resources {
          limits = { cpu = "1", memory = "1Gi" }
        }
      }
    }
  }
  depends_on = [google_project_service.jobs, google_project_iam_member.deployer_jobs]
}

# ---- The alarm clock, and the account it uses to press "run" ----
resource "google_service_account" "scheduler" {
  account_id   = "crypto-scheduler"
  display_name = "Cloud Scheduler: starts the crypto jobs"
}

resource "google_cloud_run_v2_job_iam_member" "scheduler_runs" {
  for_each = {
    hourly   = google_cloud_run_v2_job.dbt_hourly.name
    backfill = google_cloud_run_v2_job.backfill_daily.name
  }
  name     = each.value
  location = local.jobs_region
  role     = "roles/run.invoker" # may start this job, nothing else
  member   = "serviceAccount:${google_service_account.scheduler.email}"
}

resource "google_cloud_scheduler_job" "jobs" {
  for_each = {
    hourly   = { job = google_cloud_run_v2_job.dbt_hourly.name, cron = "37 * * * *", what = "Hourly dbt build" }
    backfill = { job = google_cloud_run_v2_job.backfill_daily.name, cron = "23 2 * * *", what = "Daily 1m candle top-up" }
  }
  name        = "crypto-${each.key}"
  description = each.value.what
  region      = local.jobs_region
  schedule    = each.value.cron
  time_zone   = "Etc/UTC"

  retry_config {
    retry_count = 1
  }

  http_target {
    http_method = "POST"
    uri         = "https://run.googleapis.com/v2/projects/${var.project_id}/locations/${local.jobs_region}/jobs/${each.value.job}:run"
    oauth_token {
      service_account_email = google_service_account.scheduler.email
    }
  }
  depends_on = [google_cloud_run_v2_job_iam_member.scheduler_runs]
}
