# Optional finance-owned, pre-existing billing export and dedicated buckets.
variable "billing_reporting" {
  type = object({
    query_project    = string
    export_table     = string
    invoice_bucket   = string
    report_bucket    = string
    max_bytes        = optional(number, 10000000000)
  })
  default = null
  validation {
    condition = var.billing_reporting == null ? true : (
      can(regex("^[A-Za-z0-9_-]+\\.[A-Za-z0-9_]+\\.[A-Za-z0-9_]+$", var.billing_reporting.export_table)) &&
      var.billing_reporting.invoice_bucket != var.billing_reporting.report_bucket &&
      var.billing_reporting.max_bytes > 0 &&
      floor(var.billing_reporting.max_bytes) == var.billing_reporting.max_bytes
    )
    error_message = "Supply a full billing export table, separate invoice/report buckets and positive integer byte limit."
  }
}
resource "google_service_account" "finops" {
  count      = var.billing_reporting == null ? 0 : 1
  account_id = "${var.name}-finops"
}
resource "google_service_account_iam_member" "finops_identity" {
  count              = var.billing_reporting == null ? 0 : 1
  service_account_id = google_service_account.finops[0].name
  role               = "roles/iam.workloadIdentityUser"
  member             = "serviceAccount:${var.project_id}.svc.id.goog[${var.namespace}/lsk-finops]"
  depends_on         = [google_container_cluster.main]
}
resource "google_project_iam_member" "finops_jobs" {
  count   = var.billing_reporting == null ? 0 : 1
  project = var.billing_reporting.query_project
  role    = "roles/bigquery.jobUser"
  member  = "serviceAccount:${google_service_account.finops[0].email}"
}
resource "google_bigquery_dataset_iam_member" "finops_export" {
  count      = var.billing_reporting == null ? 0 : 1
  project    = split(".", var.billing_reporting.export_table)[0]
  dataset_id = split(".", var.billing_reporting.export_table)[1]
  role       = "roles/bigquery.dataViewer"
  member     = "serviceAccount:${google_service_account.finops[0].email}"
}
resource "google_storage_bucket_iam_member" "finops_invoice" {
  count  = var.billing_reporting == null ? 0 : 1
  bucket = var.billing_reporting.invoice_bucket
  role   = "roles/storage.objectViewer"
  member = "serviceAccount:${google_service_account.finops[0].email}"
}
resource "google_storage_bucket_iam_member" "finops_report" {
  count  = var.billing_reporting == null ? 0 : 1
  bucket = var.billing_reporting.report_bucket
  role   = "roles/storage.objectUser"
  member = "serviceAccount:${google_service_account.finops[0].email}"
}
output "billing_report_config" {
  value = var.billing_reporting == null ? null : {
    service_account = google_service_account.finops[0].email
    env = {
      BILLING_QUERY_PROJECT    = var.billing_reporting.query_project
      BILLING_PLATFORM_PROJECT = var.project_id
      BILLING_EXPORT_TABLE     = var.billing_reporting.export_table
      BILLING_MAX_BYTES        = tostring(var.billing_reporting.max_bytes)
      BILLING_INVOICE_BUCKET   = var.billing_reporting.invoice_bucket
      BILLING_REPORT_BUCKET    = var.billing_reporting.report_bucket
    }
  }
}
