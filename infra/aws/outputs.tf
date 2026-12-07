output "vpc_id" {
  value = aws_vpc.hub.id
}

output "public_subnet_ids" {
  value = aws_subnet.public[*].id
}

output "gpu_vm_security_group_id" {
  description = "SkyPilot is pinned to this security group (`aws.security_group_name`, rendered from PROTOPS_SKY_SECURITY_GROUP)"
  value       = aws_security_group.gpu_vm.id
}

output "db_security_group_id" {
  value = aws_security_group.db.id
}

output "gpu_vm_instance_profile" {
  description = "SkyPilot gives the GPU VMs this instance profile (`aws.remote_identity`, rendered from PROTOPS_SKY_NODE_PROFILE)"
  value       = aws_iam_instance_profile.gpu_vm.name
}

output "image_pushers_group" {
  description = "Add the people who run `protops images push` to this IAM group"
  value       = aws_iam_group.image_pushers.name
}

output "api_host_ip" {
  description = "The API host's fixed public IP. With your own api_domain, point its A record here (sslip.io names need no record)"
  value       = aws_eip.api_host.public_ip
}

output "api_url" {
  description = "PROTOPS_API_URL for the CLI (and what cloud VMs call)"
  value       = "https://${local.api_domain}"
}

output "api_key" {
  description = "PROTOPS_API_KEY: the users' shared key (v1). scripts/cloud/env.sh writes it to a git-ignored protops_aws.env"
  value       = random_password.api_key.result
  sensitive   = true
}

output "storage_bucket" {
  value = aws_s3_bucket.storage.bucket
}

output "storage_env" {
  description = "protops-storage's settings for this hub (the env contract); the API host gets them from SSM"
  value = {
    STORAGE_TARGET    = "s3"
    STORAGE_S3_BUCKET = aws_s3_bucket.storage.bucket
    STORAGE_S3_REGION = var.region
  }
}

output "db_address" {
  value = aws_db_instance.hub.address
}

output "database_url" {
  description = "protops-db's URL, for an admin only (the API host reads it from SSM; runners and laptops never hold it, K8). TLS required"
  value       = aws_ssm_parameter.database_url.value
  sensitive   = true
}

output "registry" {
  description = "PROTOPS_REGISTRY: `protops images push` and the skypilot launcher use it"
  value       = "${local.account_id}.dkr.ecr.${var.region}.amazonaws.com"
}

output "budget_alarm" {
  value = var.budget_email == "" ? "NOT SET: give budget_email to get the AWS bill alarm" : "emails ${var.budget_email} at 80% actual / 100% forecast of $${var.monthly_budget_usd}"
}
