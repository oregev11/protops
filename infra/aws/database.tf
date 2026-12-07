# protops-db in the cloud: one small RDS Postgres.
# Only the API host talks to it (security group, networking.tf); runners and laptops use the API. It is not public unless you
# set `allowed_cidrs` for an admin. Liveness is judged by the DB's own clock (`now()`), so runners on any machine agree on heartbeats.
#
#   db.t4g.micro + 20 GB ≈ $15/month while it exists: `terraform destroy` removes it (a final snapshot stays, see below).

resource "random_password" "db" {
  length  = 32
  special = false # lands in a URL: letters and digits only
}

resource "aws_db_subnet_group" "hub" {
  name       = var.name
  subnet_ids = aws_subnet.public[*].id
}

resource "aws_db_parameter_group" "hub" {
  name   = var.name
  family = "postgres16"

  parameter {
    name  = "rds.force_ssl"
    value = "1" # TLS required
  }
}

resource "aws_db_instance" "hub" {
  identifier     = var.name
  engine         = "postgres"
  engine_version = "16"
  instance_class = var.db_instance_class

  db_name  = "protops"
  username = "protops"
  password = random_password.db.result

  allocated_storage = var.db_storage_gb
  storage_type      = "gp3"
  storage_encrypted = true

  db_subnet_group_name   = aws_db_subnet_group.hub.name
  vpc_security_group_ids = [aws_security_group.db.id]
  parameter_group_name   = aws_db_parameter_group.hub.name
  publicly_accessible    = length(var.allowed_cidrs) > 0 # private unless an admin IP is allowed; the security group admits only the API host and those

  backup_retention_period    = var.db_backup_days # AWS RDS's native automated backups
  auto_minor_version_upgrade = true
  multi_az                   = false # a lab-scale tool: one instance

  deletion_protection       = var.db_deletion_protection
  skip_final_snapshot       = var.db_skip_final_snapshot
  final_snapshot_identifier = var.db_skip_final_snapshot ? null : "${var.name}-final"

  # Created LAST. The database is the slow (~5 min) and billing resource, and nothing but the API host's URL and boot depend
  # on it, so it waits for everything else: a failure in the bucket, IAM, SSM or the registry then stops the apply BEFORE a
  # database exists to pay for and to destroy again. (Destroy runs the other way round: the database goes first.)
  depends_on = [
    aws_route_table_association.public,
    aws_s3_bucket_policy.storage,
    aws_s3_bucket_server_side_encryption_configuration.storage,
    aws_s3_bucket_lifecycle_configuration.storage,
    aws_s3_bucket_ownership_controls.storage,
    aws_ecr_lifecycle_policy.images,
    aws_iam_role_policy.gpu_vm,
    aws_iam_role_policy.sky_controller,
    aws_iam_role_policy.api_host,
    aws_iam_role_policy_attachment.api_host_ssm,
    aws_iam_instance_profile.gpu_vm,
    aws_iam_instance_profile.sky_controller,
    aws_iam_instance_profile.api_host,
    aws_iam_group_policy_attachment.image_pushers,
    aws_ssm_parameter.secrets,
    aws_ssm_parameter.storage,
    aws_ssm_parameter.launch,
    aws_budgets_budget.monthly,
  ]
}

# The API's DATABASE_URL: the API host reads it from here at boot (apihost.tf). No runner or laptop ever holds it.
resource "aws_ssm_parameter" "database_url" {
  name  = "/${var.name}/DATABASE_URL"
  type  = "SecureString"
  value = "postgresql+psycopg2://${aws_db_instance.hub.username}:${random_password.db.result}@${aws_db_instance.hub.address}:${aws_db_instance.hub.port}/${aws_db_instance.hub.db_name}?sslmode=require"
}
