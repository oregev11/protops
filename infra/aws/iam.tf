# Least privilege for the cloud hub. Three identities:
#
#   GPU VM role    what a rented VM needs and nothing else: pull images from ECR. It holds NO database, storage or SSM
#                  access; it talks to the API with a run token the launcher hands it.
#   API host role  the one machine that holds the hub's secrets: reads /protops/* from SSM, uses the bucket, pulls images, and
#                  starts/stops the VMs SkyPilot rents (it runs the skypilot launcher), handing them ONLY the VM role.
#   image pushers  a group for the people who `protops images push` from a laptop: ECR push, nothing else.
#
# SkyPilot's jobs controller VM itself launches the node VMs, so it gets its own role (`sky_controller`): EC2
# launch rights, and PassRole of the GPU VM role only. `PROTOPS_SKY_*` in settings.tf tells SkyPilot which profile is whose.
# Widen from MEASURED needs only, never to a service-wide wildcard (tests/infra refuses `ec2:*`, `s3:*`, `iam:*`, `*`).

data "aws_caller_identity" "me" {}
data "aws_partition" "this" {}

locals {
  account_id    = data.aws_caller_identity.me.account_id
  partition     = data.aws_partition.this.partition
  ssm_path      = "arn:${local.partition}:ssm:${var.region}:${local.account_id}:parameter/${var.name}/*"
  bucket_name   = "${var.name}-storage-${local.account_id}"
  bucket_arn    = "arn:${local.partition}:s3:::${local.bucket_name}"
  ecr_repos_arn = "arn:${local.partition}:ecr:${var.region}:${local.account_id}:repository/${var.name}*" # `protops` and `protops-model-*`
}

# ---- the GPU VMs' role (SkyPilot is pinned to this instance profile) ------------------------------------------------

data "aws_iam_policy_document" "ec2_trust" {
  statement {
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["ec2.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "gpu_vm" {
  name               = "${var.name}-gpu-vm"
  assume_role_policy = data.aws_iam_policy_document.ec2_trust.json
}

resource "aws_iam_instance_profile" "gpu_vm" {
  name = "${var.name}-gpu-vm"
  role = aws_iam_role.gpu_vm.name
}

data "aws_iam_policy_document" "gpu_vm" {
  statement {
    sid       = "PullImages"
    actions   = ["ecr:BatchCheckLayerAvailability", "ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer"]
    resources = [local.ecr_repos_arn]
  }

  statement {
    sid       = "LoginToEcr" # this one action has no resource-level form
    actions   = ["ecr:GetAuthorizationToken"]
    resources = ["*"]
  }
}

resource "aws_iam_role_policy" "gpu_vm" {
  name   = "protops-runner"
  role   = aws_iam_role.gpu_vm.id
  policy = data.aws_iam_policy_document.gpu_vm.json
}

# ---- what launching GPU VMs takes (shared by the API host and the SkyPilot jobs controller) --------------------------------
# SkyPilot's managed jobs run a *controller* VM that itself launches the node VMs (, so both identities
# need the same EC2 rights, and both may hand a VM only the GPU VM role.

data "aws_iam_policy_document" "launch_gpu_vms" {
  statement {
    sid = "SeeWhatIsRunning"
    actions = [
      "ec2:DescribeInstances", "ec2:DescribeInstanceTypes", "ec2:DescribeInstanceTypeOfferings",
      "ec2:DescribeImages", "ec2:DescribeKeyPairs", "ec2:DescribeSecurityGroups", "ec2:DescribeSubnets",
      "ec2:DescribeVpcs", "ec2:DescribeAvailabilityZones", "ec2:DescribeVolumes", "ec2:DescribeTags",
      "ec2:DescribeSpotPriceHistory", "ec2:DescribeRegions", "ec2:DescribeCapacityReservations", "ec2:DescribeRouteTables",
      "ec2:DescribeNetworkInterfaces", "ec2:DescribeInstanceStatus", "ec2:DescribeAccountAttributes", "ec2:DescribeSecurityGroupRules",
    ]
    resources = ["*"] # Describe* has no resource-level form
  }

  statement {
    sid       = "SeeTheGpuQuota" # SkyPilot checks the vCPU quota of a GPU family before it launches
    actions   = ["servicequotas:GetServiceQuota"]
    resources = ["*"]
  }

  statement {
    sid = "StartAndStopTheVms"
    actions = [
      "ec2:RunInstances", "ec2:StartInstances", "ec2:StopInstances", "ec2:TerminateInstances", "ec2:CreateTags",
      "ec2:ImportKeyPair", "ec2:DeleteKeyPair", "ec2:ModifyInstanceAttribute", "ec2:CreateVolume", "ec2:DeleteVolume", "ec2:AttachVolume", "ec2:DetachVolume",
    ]
    resources = ["*"]

    condition {
      test     = "StringEquals"
      variable = "aws:RequestedRegion"
      values   = [var.region]
    }
  }

  statement {
    sid       = "HandTheVmsOnlyTheirRole" # nothing else can be passed to an instance, so no privilege escalation
    actions   = ["iam:PassRole", "iam:GetRole", "iam:GetInstanceProfile"]
    resources = [aws_iam_role.gpu_vm.arn, aws_iam_instance_profile.gpu_vm.arn]
  }
}

# ---- the SkyPilot jobs controller's role (a small VM SkyPilot rents; stops itself when idle) ---------------------------------

resource "aws_iam_role" "sky_controller" {
  name               = "${var.name}-sky-controller"
  assume_role_policy = data.aws_iam_policy_document.ec2_trust.json
}

resource "aws_iam_instance_profile" "sky_controller" {
  name = "${var.name}-sky-controller"
  role = aws_iam_role.sky_controller.name
}

resource "aws_iam_role_policy" "sky_controller" {
  name   = "protops-launch-gpu-vms"
  role   = aws_iam_role.sky_controller.id
  policy = data.aws_iam_policy_document.launch_gpu_vms.json
}

# ---- the API host (runs the API and the skypilot launcher) ---------------------------------------------------------------

resource "aws_iam_role" "api_host" {
  name               = "${var.name}-api-host"
  assume_role_policy = data.aws_iam_policy_document.ec2_trust.json
}

resource "aws_iam_instance_profile" "api_host" {
  name = "${var.name}-api-host"
  role = aws_iam_role.api_host.name
}

data "aws_iam_policy_document" "api_host" {
  source_policy_documents = [data.aws_iam_policy_document.launch_gpu_vms.json]

  statement {
    sid       = "HandTheControllerItsRole" # SkyPilot launches the controller VM with this profile
    actions   = ["iam:PassRole", "iam:GetRole", "iam:GetInstanceProfile"]
    resources = [aws_iam_role.sky_controller.arn, aws_iam_instance_profile.sky_controller.arn]
  }

  statement {
    sid       = "ReadHubSettings" # apihost.tf writes the API's env file from these
    actions   = ["ssm:GetParameter", "ssm:GetParameters", "ssm:GetParametersByPath"]
    resources = [local.ssm_path]
  }

  statement {
    sid       = "DecryptHubSettings" # SecureString parameters use the AWS-managed SSM key: only through SSM
    actions   = ["kms:Decrypt"]
    resources = ["*"]

    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = ["ssm.${var.region}.amazonaws.com"]
    }
  }

  statement {
    sid       = "UseTheBucket"
    actions   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
    resources = ["${local.bucket_arn}/*"]
  }

  statement {
    sid       = "ListTheBucket"
    actions   = ["s3:ListBucket"]
    resources = [local.bucket_arn]
  }

  statement {
    sid       = "PullImages"
    actions   = ["ecr:BatchCheckLayerAvailability", "ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer"]
    resources = [local.ecr_repos_arn]
  }

  statement {
    sid       = "ListModelImages" # `protops models list` against the hub: which models are pushed, under which tags
    actions   = ["ecr:DescribeImages"]
    resources = [local.ecr_repos_arn]
  }

  statement {
    sid       = "ListModelRepositories" # listing asks about repository/* (no names given), which `repository/protops*` does not cover
    actions   = ["ecr:DescribeRepositories"]
    resources = ["arn:${local.partition}:ecr:${var.region}:${local.account_id}:repository/*"]
  }

  statement {
    sid       = "LoginToEcr"
    actions   = ["ecr:GetAuthorizationToken"]
    resources = ["*"]
  }
}

resource "aws_iam_role_policy" "api_host" {
  name   = "protops-api"
  role   = aws_iam_role.api_host.id
  policy = data.aws_iam_policy_document.api_host.json
}

# The host has no ssh (apihost.tf): SSM Session Manager and Run Command (scripts/cloud/restart_api.sh) reach it through the agent,
# which needs this AWS-managed policy to register the instance. Without it `aws ssm send-command` says "Instances not in a valid state".
resource "aws_iam_role_policy_attachment" "api_host_ssm" {
  role       = aws_iam_role.api_host.name
  policy_arn = "arn:${local.partition}:iam::aws:policy/AmazonSSMManagedInstanceCore"
}

# ---- the people who push images from a laptop -------------------------------------------------------------------------

data "aws_iam_policy_document" "image_pusher" {
  statement {
    sid = "PushImages" # protops images push
    actions = [
      "ecr:BatchCheckLayerAvailability", "ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer", "ecr:InitiateLayerUpload",
      "ecr:UploadLayerPart", "ecr:CompleteLayerUpload", "ecr:PutImage", "ecr:DescribeImages", "ecr:CreateRepository",
    ]
    resources = [local.ecr_repos_arn]
  }

  statement {
    sid       = "LoginToEcr"
    actions   = ["ecr:GetAuthorizationToken"]
    resources = ["*"]
  }
}

resource "aws_iam_policy" "image_pusher" {
  name        = "${var.name}-image-pusher"
  description = "Push the runner and model images to ECR. Nothing else: laptops reach data only through the API (K8)."
  policy      = data.aws_iam_policy_document.image_pusher.json
}

resource "aws_iam_group" "image_pushers" {
  name = "${var.name}-image-pushers"
}

resource "aws_iam_group_policy_attachment" "image_pushers" {
  group      = aws_iam_group.image_pushers.name
  policy_arn = aws_iam_policy.image_pusher.arn
}
