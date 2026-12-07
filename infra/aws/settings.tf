# The settings the API host reads at boot: every parameter under /protops/ becomes a line of the API's env file
# (apihost.tf), via the API host role (iam.tf). SecureString uses the AWS-managed SSM key (free). A rented
# GPU VM reads none of this; it gets the API's address and a run token from the launcher. /protops/DATABASE_URL is made in database.tf.

resource "random_password" "token_secret" {
  length  = 48
  special = false
}

resource "random_password" "api_key" {
  length  = 40
  special = false
}

resource "aws_ssm_parameter" "secrets" {
  for_each = {
    PROTOPS_TOKEN_SECRET = random_password.token_secret.result # signs the run tokens
    PROTOPS_API_KEY      = random_password.api_key.result      # the users' shared key (v1)
  }

  name  = "/${var.name}/${each.key}"
  type  = "SecureString"
  value = each.value
}

resource "aws_ssm_parameter" "storage" {
  for_each = {
    STORAGE_TARGET    = "s3"
    STORAGE_S3_BUCKET = aws_s3_bucket.storage.bucket
    STORAGE_S3_REGION = var.region
  }

  name  = "/${var.name}/${each.key}"
  type  = "SecureString"
  value = each.value
}

# How the API starts runners: the skypilot launcher, told where it is reachable from the internet, with its cost guards.
resource "aws_ssm_parameter" "launch" {
  for_each = {
    PROTOPS_LAUNCHER       = "skypilot"
    PROTOPS_RUNNER_API_URL = "https://${local.api_domain}"
    PROTOPS_REGISTRY       = "${local.account_id}.dkr.ecr.${var.region}.amazonaws.com"
    # the image the rented VMs run: the same :latest the API host runs (the API has no git checkout to name a commit by, so
    # `runner_image()` would fall back to a bare `protops:latest` that exists nowhere). A floating tag.
    PROTOPS_IMAGE                 = "${local.account_id}.dkr.ecr.${var.region}.amazonaws.com/protops:latest"
    AWS_REGION                    = var.region
    PROTOPS_MAX_NODES             = tostring(var.max_nodes)
    PROTOPS_MAX_LIFETIME          = var.max_lifetime
    PROTOPS_MAX_CONCURRENT_STARTS = tostring(var.max_concurrent_starts)
    PROTOPS_MONTHLY_BUDGET_USD    = tostring(var.monthly_budget_usd)
    # what SkyPilot is pinned to (protops_launchers/skyconfig.py renders ~/.sky/config.yaml from these)
    PROTOPS_SKY_INFRA              = "aws/${var.region}"
    PROTOPS_SKY_VPC_NAME           = var.name
    PROTOPS_SKY_SECURITY_GROUP     = aws_security_group.gpu_vm.name
    PROTOPS_SKY_NODE_PROFILE       = aws_iam_instance_profile.gpu_vm.name
    PROTOPS_SKY_CONTROLLER_PROFILE = aws_iam_instance_profile.sky_controller.name
  }

  name  = "/${var.name}/${each.key}"
  type  = "SecureString"
  value = each.value
}
