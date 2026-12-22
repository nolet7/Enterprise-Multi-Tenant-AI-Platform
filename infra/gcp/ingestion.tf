variable "ingestion_tenants" {
  description = "Map of short worker slug to platform tenant UUID (not credentials)."
  type        = map(string)
  default     = {}
  validation {
    condition = alltrue([for k, v in var.ingestion_tenants : can(regex("^[a-z][a-z0-9-]{0,9}$", k)) && can(regex("^[a-f0-9]{32}$", v))])
    error_message = "Worker slug must be 1–10 lowercase characters; tenant ID is 32 hex characters."
  }
}
resource "google_pubsub_topic" "ingestion" {
  name       = "${var.name}-ingestion"
  depends_on = [google_project_service.apis]
}
resource "google_pubsub_topic_iam_member" "publisher" {
  topic  = google_pubsub_topic.ingestion.name
  role   = "roles/pubsub.publisher"
  member = "serviceAccount:${google_service_account.workload["runtime"].email}"
}
resource "google_service_account" "worker" {
  for_each   = var.ingestion_tenants
  account_id = "lsk-worker-${each.key}"
}
resource "google_pubsub_subscription" "worker" {
  for_each                   = var.ingestion_tenants
  name                       = "${var.name}-ingestion-${each.key}"
  topic                      = google_pubsub_topic.ingestion.id
  filter                     = "attributes.tenant = \"${each.value}\""
  ack_deadline_seconds       = 120
  message_retention_duration = "604800s"
  expiration_policy {
    ttl = ""
  }
  retry_policy {
    minimum_backoff = "10s"
    maximum_backoff = "300s"
  }
}
resource "google_pubsub_subscription_iam_member" "subscriber" {
  for_each     = var.ingestion_tenants
  subscription = google_pubsub_subscription.worker[each.key].name
  role         = "roles/pubsub.subscriber"
  member       = "serviceAccount:${google_service_account.worker[each.key].email}"
}
resource "google_project_iam_member" "worker_sql" {
  for_each = var.ingestion_tenants
  project  = var.project_id
  role     = "roles/cloudsql.client"
  member   = "serviceAccount:${google_service_account.worker[each.key].email}"
}
resource "google_service_account_iam_member" "worker_identity" {
  for_each           = var.ingestion_tenants
  service_account_id = google_service_account.worker[each.key].name
  role               = "roles/iam.workloadIdentityUser"
  member             = "serviceAccount:${var.project_id}.svc.id.goog[${var.namespace}/lsk-worker-${each.key}]"
  depends_on         = [google_container_cluster.main]
}
output "ingestion_topic" {
  value = google_pubsub_topic.ingestion.id
}
output "ingestion_workers" {
  value = { for k, sub in google_pubsub_subscription.worker : k => {
    tenant_id = var.ingestion_tenants[k]
    subscription = sub.id
    service_account = google_service_account.worker[k].email
  } }
}
