variable "project_id" {
  description = "GCP project id"
  type        = string
}

variable "region" {
  description = "Region for BigQuery data"
  type        = string
  default     = "asia-southeast1"
}

variable "vm_zone" {
  description = "Zone for the stream reader VM. e2-micro is only free in us-west1, us-central1 and us-east1."
  type        = string
  default     = "us-central1-a"
}

variable "image" {
  description = "Container image for the stream reader"
  type        = string
}

variable "symbols" {
  type    = string
  default = "BTCUSDT,ETHUSDT,SOLUSDT,BNBUSDT,XRPUSDT"
}

variable "source_exchange" {
  description = "binance or coinbase"
  type        = string
  default     = "binance"
}

variable "spike_threshold_pct" {
  type    = string
  default = "0.3"
}

variable "raw_retention_days" {
  description = "Raw 1-second data is deleted after this many days to stay inside the free 10 GB of storage"
  type        = number
  default     = 60
}

variable "dashboard_sa_email" {
  description = "Read-only service account used by the Streamlit dashboard (created by scripts/setup_gcp.sh)"
  type        = string
  default     = ""
}

variable "jobs_image" {
  description = "Container image for the scheduled Cloud Run Jobs (dbt + loaders), built from Dockerfile.jobs"
  type        = string
}
