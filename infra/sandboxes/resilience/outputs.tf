output "project_id" {
  value = module.platform.project_id
}

output "region" {
  value = module.platform.region
}

output "cluster_name" {
  value = module.platform.cluster_name
}

output "namespace" {
  value = module.platform.namespace
}

output "image_repository" {
  value = module.platform.image_repository
}

output "sql_connection_name" {
  value = module.platform.sql_connection_name
}

output "sql_instance" {
  value = module.platform.sql_instance
}

output "sql_private_ip" {
  value = module.platform.sql_private_ip
}

output "runtime_service_account" {
  value = module.platform.runtime_service_account
}

output "migration_service_account" {
  value = module.platform.migration_service_account
}

output "secret_ids" {
  value = module.platform.secret_ids
}

output "ingestion_topic" {
  value = module.platform.ingestion_topic
}

output "restore_target" {
  value = google_sql_database_instance.restore_target.name
}
