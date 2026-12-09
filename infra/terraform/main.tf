locals {
  services = [
    "pubsub.googleapis.com",
    "bigquery.googleapis.com",
    "bigquerystorage.googleapis.com",
    "compute.googleapis.com",
    "artifactregistry.googleapis.com",
    "logging.googleapis.com",
    "monitoring.googleapis.com",
  ]
  ar_region = substr(var.vm_zone, 0, length(var.vm_zone) - 2)
}

data "google_project" "this" {}

resource "google_project_service" "services" {
  for_each           = toset(local.services)
  service            = each.value
  disable_on_destroy = false
}

# ---------------- BigQuery ----------------

resource "google_bigquery_dataset" "raw" {
  dataset_id  = "crypto_raw"
  location    = var.region
  description = "Raw stream data written by Pub/Sub BigQuery subscriptions"
  depends_on  = [google_project_service.services]
}

resource "google_bigquery_dataset" "marts" {
  dataset_id  = "crypto"
  location    = var.region
  description = "dbt models built from crypto_raw"
  depends_on  = [google_project_service.services]
}

resource "google_bigquery_table" "bars_1s" {
  dataset_id          = google_bigquery_dataset.raw.dataset_id
  table_id            = "bars_1s"
  deletion_protection = false
  description         = "1-second OHLCV bars, one row per symbol per second with trades"

  # Hourly partitions: the live dashboard only scans the last hour or two.
  time_partitioning {
    type          = "HOUR"
    field         = "window_start"
    expiration_ms = var.raw_retention_days * 24 * 3600 * 1000
  }
  clustering = ["symbol"]
  schema     = file("${path.module}/schemas/bars_1s.json")
}

resource "google_bigquery_table" "alerts" {
  dataset_id          = google_bigquery_dataset.raw.dataset_id
  table_id            = "alerts"
  deletion_protection = false
  time_partitioning {
    type  = "DAY"
    field = "window_start"
  }
  schema = file("${path.module}/schemas/alerts.json")
}

resource "google_bigquery_table" "fx_usd_myr" {
  dataset_id          = google_bigquery_dataset.raw.dataset_id
  table_id            = "fx_usd_myr"
  deletion_protection = false
  schema              = file("${path.module}/schemas/fx_usd_myr.json")
}

# ---------------- Pub/Sub ----------------

resource "google_pubsub_topic" "bars" {
  name                       = "crypto-bars-1s"
  message_retention_duration = "86400s"
  depends_on                 = [google_project_service.services]
}

resource "google_pubsub_topic" "alerts" {
  name       = "crypto-alerts"
  depends_on = [google_project_service.services]
}

# Messages BigQuery rejects (e.g. a schema mismatch) land here instead of being lost.
resource "google_pubsub_topic" "dead_letter" {
  name       = "crypto-dead-letter"
  depends_on = [google_project_service.services]
}

resource "google_pubsub_subscription" "dead_letter_inspect" {
  name                       = "crypto-dead-letter-inspect"
  topic                      = google_pubsub_topic.dead_letter.id
  message_retention_duration = "604800s"
  expiration_policy {
    ttl = ""
  }
}

locals {
  pubsub_agent = "serviceAccount:service-${data.google_project.this.number}@gcp-sa-pubsub.iam.gserviceaccount.com"
}

resource "google_bigquery_dataset_iam_member" "pubsub_writer" {
  dataset_id = google_bigquery_dataset.raw.dataset_id
  role       = "roles/bigquery.dataEditor"
  member     = local.pubsub_agent
}

resource "google_pubsub_topic_iam_member" "dead_letter_publisher" {
  topic  = google_pubsub_topic.dead_letter.id
  role   = "roles/pubsub.publisher"
  member = local.pubsub_agent
}

resource "google_pubsub_subscription" "bars_to_bq" {
  name  = "crypto-bars-1s-to-bigquery"
  topic = google_pubsub_topic.bars.id

  bigquery_config {
    table               = "${var.project_id}.${google_bigquery_dataset.raw.dataset_id}.${google_bigquery_table.bars_1s.table_id}"
    use_table_schema    = true
    drop_unknown_fields = true
  }
  dead_letter_policy {
    dead_letter_topic     = google_pubsub_topic.dead_letter.id
    max_delivery_attempts = 5
  }
  expiration_policy {
    ttl = ""
  }
  depends_on = [google_bigquery_dataset_iam_member.pubsub_writer]
}

resource "google_pubsub_subscription_iam_member" "bars_dlq_subscriber" {
  subscription = google_pubsub_subscription.bars_to_bq.name
  role         = "roles/pubsub.subscriber"
  member       = local.pubsub_agent
}

resource "google_pubsub_subscription" "alerts_to_bq" {
  name  = "crypto-alerts-to-bigquery"
  topic = google_pubsub_topic.alerts.id

  bigquery_config {
    table               = "${var.project_id}.${google_bigquery_dataset.raw.dataset_id}.${google_bigquery_table.alerts.table_id}"
    use_table_schema    = true
    drop_unknown_fields = true
  }
  dead_letter_policy {
    dead_letter_topic     = google_pubsub_topic.dead_letter.id
    max_delivery_attempts = 5
  }
  expiration_policy {
    ttl = ""
  }
  depends_on = [google_bigquery_dataset_iam_member.pubsub_writer]
}

resource "google_pubsub_subscription_iam_member" "alerts_dlq_subscriber" {
  subscription = google_pubsub_subscription.alerts_to_bq.name
  role         = "roles/pubsub.subscriber"
  member       = local.pubsub_agent
}

# ---------------- Container registry ----------------

resource "google_artifact_registry_repository" "images" {
  location      = local.ar_region
  repository_id = "crypto-stream"
  format        = "DOCKER"
  # Keep storage near the free 0.5 GB: only the newest 2 versions of each image are kept.
  cleanup_policies {
    id     = "keep-latest-2"
    action = "KEEP"
    most_recent_versions {
      keep_count = 2
    }
  }
  cleanup_policies {
    id     = "delete-old"
    action = "DELETE"
    condition {
      older_than = "86400s"
    }
  }
  depends_on = [google_project_service.services]
}

# ---------------- Stream reader VM ----------------

resource "google_service_account" "reader" {
  account_id   = "crypto-stream-reader"
  display_name = "Crypto stream reader (publishes to Pub/Sub)"
}

resource "google_pubsub_topic_iam_member" "reader_bars" {
  topic  = google_pubsub_topic.bars.id
  role   = "roles/pubsub.publisher"
  member = "serviceAccount:${google_service_account.reader.email}"
}

resource "google_pubsub_topic_iam_member" "reader_alerts" {
  topic  = google_pubsub_topic.alerts.id
  role   = "roles/pubsub.publisher"
  member = "serviceAccount:${google_service_account.reader.email}"
}

resource "google_artifact_registry_repository_iam_member" "reader_pull" {
  location   = google_artifact_registry_repository.images.location
  repository = google_artifact_registry_repository.images.name
  role       = "roles/artifactregistry.reader"
  member     = "serviceAccount:${google_service_account.reader.email}"
}

resource "google_project_iam_member" "reader_logs" {
  for_each = toset(["roles/logging.logWriter", "roles/monitoring.metricWriter"])
  project  = var.project_id
  role     = each.value
  member   = "serviceAccount:${google_service_account.reader.email}"
}

resource "google_compute_instance" "reader" {
  name         = "crypto-stream-reader"
  machine_type = "e2-micro" # free tier
  zone         = var.vm_zone
  tags         = ["crypto-stream-reader"]

  boot_disk {
    initialize_params {
      image = "cos-cloud/cos-stable"
      size  = 10
      type  = "pd-standard" # free tier covers 30 GB of standard disk
    }
  }

  network_interface {
    network = "default"
    access_config {} # outbound internet to reach the exchange
  }

  metadata = {
    google-logging-enabled = "true"
    startup-script = templatefile("${path.module}/startup.sh.tftpl", {
      image               = var.image
      ar_host             = "${local.ar_region}-docker.pkg.dev"
      project             = var.project_id
      source_exchange     = var.source_exchange
      symbols             = var.symbols
      spike_threshold_pct = var.spike_threshold_pct
    })
  }

  service_account {
    email  = google_service_account.reader.email
    scopes = ["cloud-platform"]
  }

  scheduling {
    automatic_restart   = true
    on_host_maintenance = "MIGRATE"
  }

  allow_stopping_for_update = true
  depends_on                = [google_project_service.services]
}

# No inbound traffic is needed at all.
resource "google_compute_firewall" "deny_ingress" {
  name      = "crypto-stream-reader-deny-ingress"
  network   = "default"
  direction = "INGRESS"
  priority  = 900
  deny {
    protocol = "all"
  }
  source_ranges = ["0.0.0.0/0"]
  target_tags   = ["crypto-stream-reader"]
}

# ---------------- Dashboard read access ----------------

resource "google_bigquery_dataset_iam_member" "dashboard_raw" {
  count      = var.dashboard_sa_email == "" ? 0 : 1
  dataset_id = google_bigquery_dataset.raw.dataset_id
  role       = "roles/bigquery.dataViewer"
  member     = "serviceAccount:${var.dashboard_sa_email}"
}

resource "google_bigquery_dataset_iam_member" "dashboard_marts" {
  count      = var.dashboard_sa_email == "" ? 0 : 1
  dataset_id = google_bigquery_dataset.marts.dataset_id
  role       = "roles/bigquery.dataViewer"
  member     = "serviceAccount:${var.dashboard_sa_email}"
}

resource "google_project_iam_member" "dashboard_jobs" {
  count   = var.dashboard_sa_email == "" ? 0 : 1
  project = var.project_id
  role    = "roles/bigquery.jobUser"
  member  = "serviceAccount:${var.dashboard_sa_email}"
}

# ---------------- Alerting: tell me if the stream stops ----------------

resource "google_monitoring_alert_policy" "stream_stalled" {
  display_name = "Crypto stream stalled (no Pub/Sub messages for 10 minutes)"
  combiner     = "OR"
  conditions {
    display_name = "No messages published to crypto-bars-1s"
    condition_absent {
      filter   = "resource.type = \"pubsub_topic\" AND resource.labels.topic_id = \"${google_pubsub_topic.bars.name}\" AND metric.type = \"pubsub.googleapis.com/topic/send_message_operation_count\""
      duration = "600s"
      aggregations {
        alignment_period   = "300s"
        per_series_aligner = "ALIGN_SUM"
      }
    }
  }
  depends_on = [google_project_service.services]
}

# ---------------- Historical candles (backfill) ----------------

resource "google_bigquery_table" "klines" {
  dataset_id          = google_bigquery_dataset.raw.dataset_id
  table_id            = "klines"
  deletion_protection = false
  description         = "Historical candles from Binance's public REST API, loaded by the backfill workflow. Never expires."
  time_partitioning {
    type  = "MONTH"
    field = "open_time"
  }
  clustering = ["candle_interval", "symbol"]
  schema     = file("${path.module}/schemas/klines.json")
}
