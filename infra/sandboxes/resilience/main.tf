# Standalone state, separate approved billable project, no production imports.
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
  region  = "us-central1"
}

variable "project_id" {
  type = string
  validation {
    condition     = can(regex("^lsk-drill-[a-z0-9-]{1,18}[a-z0-9]$", var.project_id))
    error_message = "Choose a separate approved lsk-drill-* project, never the live project."
  }
}

variable "admin_cidr" {
  type = string
  validation {
    condition     = try(can(cidrnetmask(var.admin_cidr)) && tonumber(split("/", var.admin_cidr)[1]) >= 24, false)
    error_message = "Use an approved narrow workstation IPv4 CIDR."
  }
}

variable "max_nodes" {
  type    = number
  default = 4
  validation {
    condition     = var.max_nodes >= 2 && var.max_nodes <= 6 && floor(var.max_nodes) == var.max_nodes
    error_message = "Use 2–6 nodes for this explicitly disposable lab."
  }
}

module "platform" {
  source             = "../../gcp"
  project_id         = var.project_id
  region             = "us-central1"
  name               = "lsk-drill-capacity"
  namespace          = "lsk-drill-capacity"
  admin_cidr         = var.admin_cidr
  node_zones         = ["us-central1-a", "us-central1-b"]
  max_nodes          = var.max_nodes
  machine_type       = "e2-standard-2"
  db_tier            = "db-custom-2-7680"
  db_ha              = true
  deletion_protection = false
  resilience_sandbox = true
}

# Capacity source doubles as the DR source, keeping cost lower. Only synthetic
# fixtures are allowed on this private instance.
resource "google_sql_database_instance" "restore_target" {
  project             = var.project_id
  name                = "lsk-drill-target"
  region              = "us-central1"
  database_version    = "POSTGRES_16"
  deletion_protection = false
  settings {
    tier                        = "db-custom-2-7680"
    edition                     = "ENTERPRISE"
    availability_type           = "REGIONAL"
    disk_size                   = 20
    disk_autoresize             = true
    deletion_protection_enabled = false
    user_labels                 = { lsk-purpose = "disposable-dr-target" }
    ip_configuration {
      ipv4_enabled    = false
      private_network = module.platform.network_id
      ssl_mode        = "ENCRYPTED_ONLY"
    }
    backup_configuration {
      enabled                        = true
      point_in_time_recovery_enabled = true
      transaction_log_retention_days = 7
    }
  }
  # Wait for the child module's private service access and API resources.
  depends_on = [module.platform]
}
