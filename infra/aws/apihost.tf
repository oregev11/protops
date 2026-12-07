# The API host: the one always-on machine of the cloud hub. The rule that no GPU machine holds credentials makes the API the only client of
# the DB and the bucket, so rented GPU VMs must reach it over HTTPS from the internet; this is where it runs.
#
#   GPU VM / laptop ──https://<api_domain>──► Caddy (TLS) ──► protops serve :8000 ──► RDS · S3 · SkyPilot (rents the VMs)
#
# One small x86 EC2 (≈ $15/month) with an Elastic IP. At boot (apihost_user_data.sh.tftpl): Docker, an ECR login, the settings
# under /protops/ from SSM written to a root-only env file, `migrate`, then `serve` and Caddy. No ssh: use SSM Session Manager.
#
# Applied to a real account: a mock run completed on a rented T4 through this host (setup.md C.3). It is a t3.medium:
# a t3.small was OOM-killed when SkyPilot's server started next to the API.

data "aws_ssm_parameter" "al2023_x86" {
  name = "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64"
}

# The name the API is reached by. Yours (var.api_domain), or, when empty, `<elastic-ip-with-dashes>.sslip.io`: a free public name
# that always resolves to that IP, for which Let's Encrypt issues a real certificate. The IP exists before the host (it is a
# separate resource, below), so Terraform can compute the name inside one apply.
locals {
  api_domain = var.api_domain != "" ? var.api_domain : "${replace(aws_eip.api_host.public_ip, ".", "-")}.sslip.io"
}

resource "aws_instance" "api_host" {
  ami                    = data.aws_ssm_parameter.al2023_x86.value
  instance_type          = var.api_instance_type
  subnet_id              = aws_subnet.public[0].id
  vpc_security_group_ids = [aws_security_group.api_host.id]
  iam_instance_profile   = aws_iam_instance_profile.api_host.name

  metadata_options {
    http_tokens = "required" # IMDSv2 only
  }

  root_block_device {
    volume_size = 20
    encrypted   = true
  }

  user_data = templatefile("${path.module}/apihost_user_data.sh.tftpl", {
    region     = var.region
    name       = var.name
    registry   = "${local.account_id}.dkr.ecr.${var.region}.amazonaws.com"
    api_domain = local.api_domain
  })
  user_data_replace_on_change = true

  tags = { Name = "${var.name}-api-host" }

  depends_on = [aws_ssm_parameter.secrets, aws_ssm_parameter.storage, aws_ssm_parameter.launch, aws_ssm_parameter.database_url]
}

resource "aws_eip" "api_host" {
  domain = "vpc"
  tags   = { Name = "${var.name}-api-host" }
}

resource "aws_eip_association" "api_host" {
  instance_id   = aws_instance.api_host.id
  allocation_id = aws_eip.api_host.id
}
