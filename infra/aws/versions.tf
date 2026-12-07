terraform {
  required_version = ">= 1.10" # native S3 state locking (use_lockfile), no DynamoDB

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }

    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
  }

  # Partial: scripts/cloud/bootstrap.sh creates the bucket and passes it with -backend-config.
  backend "s3" {}
}

provider "aws" {
  region = var.region

  default_tags {
    tags = local.tags # everything is tagged project=protops: destroy.sh checks nothing tagged is left
  }
}
