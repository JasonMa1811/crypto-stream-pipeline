terraform {
  required_version = ">= 1.6"
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 6.14"
    }
  }
  # Bucket name is passed at init time: terraform init -backend-config="bucket=<project>-tfstate"
  backend "gcs" {
    prefix = "crypto-stream-pipeline"
  }
}

provider "google" {
  project = var.project_id
  region  = var.region
}
