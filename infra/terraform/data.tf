variable "enable_managed_database" {
  type        = bool
  default     = false
  description = "Creates billed RDS resources. Requires explicit approval."
}
resource "aws_db_subnet_group" "platform" {
  count      = var.enable_managed_database ? 1 : 0
  name       = "${var.name}-database"
  subnet_ids = aws_subnet.private[*].id
}
resource "aws_security_group" "database" {
  count       = var.enable_managed_database ? 1 : 0
  name        = "${var.name}-database"
  description = "PostgreSQL only from the EKS cluster security group"
  vpc_id      = aws_vpc.main.id
  ingress {
    from_port       = 5432
    to_port         = 5432
    protocol        = "tcp"
    security_groups = [aws_eks_cluster.main.vpc_config[0].cluster_security_group_id]
  }
}
resource "aws_db_instance" "platform" {
  count                          = var.enable_managed_database ? 1 : 0
  identifier                     = "${var.name}-platform"
  engine                         = "postgres"
  engine_version                 = "16"
  instance_class                 = "db.t4g.medium"
  allocated_storage              = 20
  max_allocated_storage          = 100
  storage_encrypted              = true
  db_name                        = "platform"
  username                       = "platform_owner"
  manage_master_user_password    = true
  db_subnet_group_name           = aws_db_subnet_group.platform[0].name
  vpc_security_group_ids         = [aws_security_group.database[0].id]
  publicly_accessible            = false
  multi_az                       = true
  backup_retention_period        = 7
  deletion_protection            = true
  skip_final_snapshot            = false
  final_snapshot_identifier      = "${var.name}-platform-final"
  performance_insights_enabled   = true
}
output "database_endpoint" {
  value = try(aws_db_instance.platform[0].address, null)
}
