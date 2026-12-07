# The cloud hub's network: one VPC, two public subnets, no NAT gateway (it costs ~$32/month and
# the VMs only need to reach AWS services and the internet outbound). The rule is that a GPU VM talks to the API and nothing else, so the DB
# accepts only the API host (and `allowed_cidrs`, your admin IP, if you set any); the API host's HTTPS is the one thing open
# to the world (rented VMs have changing addresses; every call carries a run token); ssh to a VM (run shell) only `allowed_cidrs`.
#
#   GPU VM (SkyPilot, sg gpu_vm) ──443──► API host (sg api_host) ──5432──► DB (sg db)
#   admin (allowed_cidrs) ──22──► GPU VM · ──5432──► DB          GPU VM ──egress──► the API · ECR

data "aws_availability_zones" "available" {
  state = "available"
}

locals {
  azs = slice(data.aws_availability_zones.available.names, 0, 2) # RDS needs a subnet group over >= 2 AZs
}

resource "aws_vpc" "hub" {
  cidr_block           = var.vpc_cidr
  enable_dns_support   = true
  enable_dns_hostnames = true
  tags                 = { Name = var.name }
}

resource "aws_internet_gateway" "hub" {
  vpc_id = aws_vpc.hub.id
  tags   = { Name = var.name }
}

resource "aws_subnet" "public" {
  count                   = length(local.azs)
  vpc_id                  = aws_vpc.hub.id
  availability_zone       = local.azs[count.index]
  cidr_block              = cidrsubnet(var.vpc_cidr, 8, count.index)
  map_public_ip_on_launch = true # GPU VMs need a public IP to pull images / reach SSM with no NAT
  tags                    = { Name = "${var.name}-public-${local.azs[count.index]}" }
}

resource "aws_route_table" "public" {
  vpc_id = aws_vpc.hub.id

  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.hub.id
  }

  tags = { Name = "${var.name}-public" }
}

resource "aws_route_table_association" "public" {
  count          = length(aws_subnet.public)
  subnet_id      = aws_subnet.public[count.index].id
  route_table_id = aws_route_table.public.id
}

# The security group SkyPilot is pinned to for the GPU VMs.
resource "aws_security_group" "gpu_vm" {
  name        = "${var.name}-gpu-vm"
  description = "protops GPU VMs: outbound anywhere (the API, ECR), ssh only from allowed_cidrs"
  vpc_id      = aws_vpc.hub.id
  tags        = { Name = "${var.name}-gpu-vm" }
}

resource "aws_vpc_security_group_egress_rule" "gpu_vm_out" {
  security_group_id = aws_security_group.gpu_vm.id
  ip_protocol       = "-1"
  cidr_ipv4         = "0.0.0.0/0"
  description       = "the API, ECR, package mirrors"
}

resource "aws_vpc_security_group_ingress_rule" "gpu_vm_ssh" {
  for_each          = toset(var.allowed_cidrs)
  security_group_id = aws_security_group.gpu_vm.id
  ip_protocol       = "tcp"
  from_port         = 22
  to_port           = 22
  cidr_ipv4         = each.value
  description       = "run shell"
}

# SkyPilot reaches every VM it rents over ssh: the API host provisions the jobs controller, the controller provisions the
# GPU VMs, and the VMs of one job talk to each other. SkyPilot leaves a security group it did not create alone.
resource "aws_vpc_security_group_ingress_rule" "gpu_vm_ssh_from_api_host" {
  security_group_id            = aws_security_group.gpu_vm.id
  referenced_security_group_id = aws_security_group.api_host.id
  ip_protocol                  = "tcp"
  from_port                    = 22
  to_port                      = 22
  description                  = "SkyPilot on the API host provisions its VMs"
}

# SkyPilot connects to a VM by its PUBLIC address: from the API host (to the jobs controller) and from the controller (to
# the GPU VMs). AWS does not match a security-group reference against traffic that arrives through a public address
# (measured: a VM's private port 22 was open to the group, its public one was not), and the controller's public
# address is new every time it is created, so only a range can name it. Default: anywhere, like SkyPilot's own security
# group; every VM accepts only SkyPilot's generated key. Narrow `vm_ssh_cidrs` once the controller's address is pinned.
resource "aws_vpc_security_group_ingress_rule" "gpu_vm_ssh_sky" {
  for_each          = toset(var.vm_ssh_cidrs)
  security_group_id = aws_security_group.gpu_vm.id
  cidr_ipv4         = each.value
  ip_protocol       = "tcp"
  from_port         = 22
  to_port           = 22
  description       = "SkyPilot reaches its VMs by public address (var.vm_ssh_cidrs)"
}

resource "aws_vpc_security_group_ingress_rule" "gpu_vm_internal" {
  security_group_id            = aws_security_group.gpu_vm.id
  referenced_security_group_id = aws_security_group.gpu_vm.id
  ip_protocol                  = "-1"
  description                  = "the controller and the nodes of a job talk to each other"
}

resource "aws_security_group" "api_host" {
  name        = "${var.name}-api-host"
  description = "protops API host: HTTPS from anywhere (run tokens and the API key guard it), nothing else"
  vpc_id      = aws_vpc.hub.id
  tags        = { Name = "${var.name}-api-host" }
}

resource "aws_vpc_security_group_egress_rule" "api_host_out" {
  security_group_id = aws_security_group.api_host.id
  ip_protocol       = "-1"
  cidr_ipv4         = "0.0.0.0/0"
  description       = "the DB, S3, SSM, ECR, EC2 (SkyPilot), the internet"
}

resource "aws_vpc_security_group_ingress_rule" "api_host_https" {
  security_group_id = aws_security_group.api_host.id
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
  cidr_ipv4         = "0.0.0.0/0" # the one deliberate opening: rented GPU VMs and your laptop reach the API here
  description       = "the API over TLS"
}

resource "aws_vpc_security_group_ingress_rule" "api_host_acme" {
  security_group_id = aws_security_group.api_host.id
  ip_protocol       = "tcp"
  from_port         = 80
  to_port           = 80
  cidr_ipv4         = "0.0.0.0/0" # Let's Encrypt's HTTP challenge (Caddy); it only redirects to https otherwise
  description       = "certificate challenge and redirect to https"
}

resource "aws_security_group" "db" {
  name        = "${var.name}-db"
  description = "protops DB: Postgres from the API host (and allowed_cidrs) only"
  vpc_id      = aws_vpc.hub.id
  tags        = { Name = "${var.name}-db" }
}

resource "aws_vpc_security_group_ingress_rule" "db_from_cidrs" {
  for_each          = toset(var.allowed_cidrs)
  security_group_id = aws_security_group.db.id
  ip_protocol       = "tcp"
  from_port         = 5432
  to_port           = 5432
  cidr_ipv4         = each.value
  description       = "an admin psql"
}

resource "aws_vpc_security_group_ingress_rule" "db_from_api_host" {
  security_group_id            = aws_security_group.db.id
  ip_protocol                  = "tcp"
  from_port                    = 5432
  to_port                      = 5432
  referenced_security_group_id = aws_security_group.api_host.id
  description                  = "the API host: the only DB client (K8)"
}
