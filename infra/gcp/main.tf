terraform {
  required_version = ">= 1.7"
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 6.0"
    }
  }
}
provider "google" {
  project = var.project_id
  region  = var.region
}

resource "google_project_service" "apis" {
  for_each = toset([
    "compute.googleapis.com", "container.googleapis.com", "sqladmin.googleapis.com",
    "servicenetworking.googleapis.com", "artifactregistry.googleapis.com",
    "iam.googleapis.com", "iamcredentials.googleapis.com", "secretmanager.googleapis.com",
    "logging.googleapis.com", "monitoring.googleapis.com", "sts.googleapis.com", "pubsub.googleapis.com", "bigquery.googleapis.com"
  ])
  service            = each.key
  disable_on_destroy = false
}

resource "google_compute_network" "main" {
  name                    = var.name
  auto_create_subnetworks = false
  depends_on              = [google_project_service.apis]
}
resource "google_compute_subnetwork" "gke" {
  name                     = "${var.name}-gke"
  region                   = var.region
  network                  = google_compute_network.main.id
  ip_cidr_range            = "10.60.0.0/20"
  private_ip_google_access = true
  secondary_ip_range {
    range_name    = "pods"
    ip_cidr_range = "10.64.0.0/14"
  }
  secondary_ip_range {
    range_name    = "services"
    ip_cidr_range = "10.68.0.0/20"
  }
}
resource "google_compute_router" "main" {
  name    = "${var.name}-router"
  network = google_compute_network.main.id
  region  = var.region
}
resource "google_compute_router_nat" "main" {
  name                               = "${var.name}-nat"
  router                             = google_compute_router.main.name
  region                             = var.region
  nat_ip_allocate_option             = "AUTO_ONLY"
  source_subnetwork_ip_ranges_to_nat = "ALL_SUBNETWORKS_ALL_IP_RANGES"
}
resource "google_compute_global_address" "sql" {
  name          = "${var.name}-psa"
  purpose       = "VPC_PEERING"
  address_type  = "INTERNAL"
  prefix_length = 16
  network       = google_compute_network.main.id
}
resource "google_service_networking_connection" "sql" {
  network                 = google_compute_network.main.id
  service                 = "servicenetworking.googleapis.com"
  reserved_peering_ranges = [google_compute_global_address.sql.name]
}
resource "google_artifact_registry_repository" "platform" {
  location      = var.region
  repository_id = var.name
  format        = "DOCKER"
  docker_config {
    immutable_tags = true
  }
  depends_on = [google_project_service.apis]
}
resource "google_service_account" "node" {
  account_id   = "${var.name}-node"
  display_name = "GKE node identity"
  depends_on   = [google_project_service.apis]
}
resource "google_project_iam_member" "node" {
  project = var.project_id
  role    = "roles/container.defaultNodeServiceAccount"
  member  = "serviceAccount:${google_service_account.node.email}"
}
resource "google_artifact_registry_repository_iam_member" "node" {
  location   = google_artifact_registry_repository.platform.location
  repository = google_artifact_registry_repository.platform.name
  role       = "roles/artifactregistry.reader"
  member     = "serviceAccount:${google_service_account.node.email}"
}
resource "google_container_cluster" "main" {
  name                     = var.name
  location                 = var.region
  network                  = google_compute_network.main.id
  subnetwork               = google_compute_subnetwork.gke.id
  node_locations           = var.node_zones
  remove_default_node_pool = true
  initial_node_count       = 1
  deletion_protection      = var.deletion_protection
  networking_mode          = "VPC_NATIVE"
  datapath_provider        = "ADVANCED_DATAPATH"
  resource_labels = var.resilience_sandbox ? { lsk-purpose = "disposable-capacity" } : null
  release_channel {
    channel = "REGULAR"
  }
  ip_allocation_policy {
    cluster_secondary_range_name  = "pods"
    services_secondary_range_name = "services"
  }
  private_cluster_config {
    enable_private_nodes    = true
    enable_private_endpoint = false
    master_ipv4_cidr_block  = "172.16.0.0/28"
  }
  master_authorized_networks_config {
    cidr_blocks {
      cidr_block   = var.admin_cidr
      display_name = "Approved deployment workstation"
    }
  }
  workload_identity_config {
    workload_pool = "${var.project_id}.svc.id.goog"
  }
  monitoring_config {
    enable_components = ["SYSTEM_COMPONENTS"]
    managed_prometheus {
      enabled = true
    }
  }
  logging_config {
    enable_components = ["SYSTEM_COMPONENTS", "WORKLOADS"]
  }
  # The inline configuration is creation-only: GKE removes this temporary pool.
  # Manage ongoing node configuration through google_container_node_pool.cpu.
  lifecycle {
    ignore_changes = [node_config]
    precondition {
      condition = !var.resilience_sandbox || (startswith(var.project_id, "lsk-drill-") && startswith(var.name, "lsk-drill-") && startswith(var.namespace, "lsk-drill-"))
      error_message = "Resilience mode is restricted to dedicated lsk-drill-* projects, clusters and namespaces."
    }
  }
  # GKE creates a temporary default pool before removing it.
  node_config {
    service_account = google_service_account.node.email
    oauth_scopes    = ["https://www.googleapis.com/auth/cloud-platform"]
    disk_type       = var.node_boot_disk_type
    disk_size_gb    = 30
  }
  depends_on = [google_project_iam_member.node, google_artifact_registry_repository_iam_member.node]
}
resource "google_container_node_pool" "cpu" {
  name     = "platform-cpu"
  location = var.region
  cluster  = google_container_cluster.main.name
  node_locations = var.node_zones
  initial_node_count = 1
  autoscaling {
    total_min_node_count = length(var.node_zones)
    total_max_node_count = var.max_nodes
  }
  management {
    auto_repair  = true
    auto_upgrade = true
  }
  node_config {
    machine_type    = var.machine_type
    service_account = google_service_account.node.email
    oauth_scopes    = ["https://www.googleapis.com/auth/cloud-platform"]
    disk_type       = var.node_boot_disk_type
    disk_size_gb    = 50
    image_type      = "COS_CONTAINERD"
    workload_metadata_config {
      mode = "GKE_METADATA"
    }
    shielded_instance_config {
      enable_secure_boot          = true
      enable_integrity_monitoring = true
    }
  }
}
resource "google_sql_database_instance" "main" {
  name                = var.name
  region              = var.region
  database_version    = "POSTGRES_16"
  deletion_protection = var.deletion_protection
  settings {
    tier                        = var.db_tier
    edition                     = "ENTERPRISE"
    user_labels                 = var.resilience_sandbox ? { lsk-purpose = "disposable-dr-source" } : null
    availability_type           = var.db_ha ? "REGIONAL" : "ZONAL"
    disk_autoresize             = true
    disk_size                   = 20
    deletion_protection_enabled = var.deletion_protection
    ip_configuration {
      ipv4_enabled    = false
      private_network = google_compute_network.main.id
      ssl_mode        = "ENCRYPTED_ONLY"
    }
    backup_configuration {
      enabled                        = true
      point_in_time_recovery_enabled = true
      transaction_log_retention_days = 7
    }
  }
  lifecycle {
    precondition {
      condition = !var.resilience_sandbox || (startswith(var.project_id, "lsk-drill-") && startswith(var.name, "lsk-drill-") && startswith(var.namespace, "lsk-drill-"))
      error_message = "Resilience mode is restricted to dedicated lsk-drill-* projects, clusters and namespaces."
    }
  }
  depends_on = [google_service_networking_connection.sql]
}
resource "google_sql_database" "platform" {
  name     = "platform"
  instance = google_sql_database_instance.main.name
}

# Separate proxy identities. Neither identity can read the database passwords from Secret Manager.
resource "google_service_account" "workload" {
  for_each     = toset(["runtime", "migration"])
  account_id   = "${var.name}-${each.key}"
  display_name = "Platform ${each.key} Cloud SQL connector"
  depends_on   = [google_project_service.apis]
}
resource "google_project_iam_member" "sql_client" {
  for_each = google_service_account.workload
  project  = var.project_id
  role     = "roles/cloudsql.client"
  member   = "serviceAccount:${each.value.email}"
}
resource "google_service_account_iam_member" "workload" {
  for_each           = google_service_account.workload
  service_account_id = each.value.name
  role               = "roles/iam.workloadIdentityUser"
  member             = "serviceAccount:${var.project_id}.svc.id.goog[${var.namespace}/lsk-${each.key}]"
  depends_on         = [google_container_cluster.main]
}
# Only containers are created by Terraform: values never enter Terraform state.
resource "google_secret_manager_secret" "platform" {
  for_each  = toset(["db-owner", "db-app", "bootstrap"])
  secret_id = "${var.name}-${each.key}"
  replication {
    auto {}
  }
  depends_on = [google_project_service.apis]
}

