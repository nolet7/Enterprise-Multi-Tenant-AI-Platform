output "project_id" {
  value = var.project_id
}
output "region" {
  value = var.region
}
output "cluster_name" {
  value = google_container_cluster.main.name
}
output "namespace" {
  value = var.namespace
}
output "image_repository" {
  value = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.platform.repository_id}/platform"
}
output "sql_connection_name" {
  value = google_sql_database_instance.main.connection_name
}
output "sql_instance" {
  value = google_sql_database_instance.main.name
}
output "sql_private_ip" {
  value = google_sql_database_instance.main.private_ip_address
}
output "runtime_service_account" {
  value = google_service_account.workload["runtime"].email
}
output "migration_service_account" {
  value = google_service_account.workload["migration"].email
}
output "secret_ids" {
  value = { for k, v in google_secret_manager_secret.platform : k => v.secret_id }
}


output "network_id" {
  value = google_compute_network.main.id
}
