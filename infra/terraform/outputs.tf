output "artifact_registry" {
  value = "${google_artifact_registry_repository.images.location}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.images.repository_id}"
}

output "reader_vm" {
  value = google_compute_instance.reader.name
}

output "reader_zone" {
  value = google_compute_instance.reader.zone
}

output "github_wif_provider" {
  description = "Goes in .github/actions/gcp-login/action.yml as workload_identity_provider"
  value       = google_iam_workload_identity_pool_provider.github.name
}

output "dbt_job" {
  description = "Run it by hand: gcloud run jobs execute <name> --region <region> --wait"
  value       = "${google_cloud_run_v2_job.dbt_hourly.name} (${local.jobs_region})"
}
