output "artifact_registry" {
  value = "${google_artifact_registry_repository.images.location}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.images.repository_id}"
}

output "reader_vm" {
  value = google_compute_instance.reader.name
}

output "reader_zone" {
  value = google_compute_instance.reader.zone
}
