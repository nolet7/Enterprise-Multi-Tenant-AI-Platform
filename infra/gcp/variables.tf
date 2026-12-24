variable "project_id" {
  type = string
}
variable "region" {
  type    = string
  default = "us-central1"
}
variable "name" {
  type    = string
  default = "lsk-ai"
  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{2,18}[a-z0-9]$", var.name))
    error_message = "Use 4–20 lowercase letters, digits or hyphens."
  }
}
variable "namespace" {
  type    = string
  default = "lsk-platform"
}
variable "admin_cidr" {
  description = "Approved workstation public IPv4 CIDR (/24 or narrower), never 0.0.0.0/0."
  type        = string
  validation {
    condition     = try(can(cidrnetmask(var.admin_cidr)) && tonumber(split("/", var.admin_cidr)[1]) >= 24, false)
    error_message = "Use a restricted IPv4 CIDR."
  }
}
variable "node_zones" {
  type    = list(string)
  default = ["us-central1-a", "us-central1-b"]
  validation {
    condition     = length(distinct(var.node_zones)) >= 1
    error_message = "Select at least one zone in the selected region."
  }
}
variable "max_nodes" {
  type    = number
  default = 6
}
variable "machine_type" {
  type    = string
  default = "e2-standard-2"
}
variable "db_tier" {
  type    = string
  default = "db-custom-2-7680"
}
variable "db_ha" {
  type    = bool
  default = true
}
variable "deletion_protection" {
  description = "Leave enabled in production. Disable by reviewed apply before intentional teardown."
  type        = bool
  default     = true
}

variable "node_boot_disk_type" {
  description = "GKE boot disks for temporary and managed node pools (pd-standard for quota-constrained labs)."
  type        = string
  default     = "pd-balanced"
  validation {
    condition     = contains(["pd-standard", "pd-balanced", "pd-ssd"], var.node_boot_disk_type)
    error_message = "Use pd-standard, pd-balanced, or pd-ssd."
  }
}


# Opt-in only for the isolated resilience root. Existing live configuration keeps
# its default labels and deletion protection.
variable "resilience_sandbox" {
  type    = bool
  default = false
}
