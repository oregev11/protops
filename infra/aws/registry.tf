# The registry for the runner and model images: `protops images push …` lands here, SkyPilot VMs pull from here.
# PROTOPS_REGISTRY = <account>.dkr.ecr.<region>.amazonaws.com  ->  <registry>/protops:<sha>, <registry>/protops-model-<name>:<sha>

resource "aws_ecr_repository" "images" {
  for_each             = toset(var.ecr_repositories)
  name                 = each.value
  image_tag_mutability = "MUTABLE" # `images push` tags a model by commit and moves `:latest` to it; the runner image is only used by commit
  force_delete         = true      # images are rebuildable: `terraform destroy` must leave nothing

  image_scanning_configuration {
    scan_on_push = false # a lab tool; scanning is a paid/noisy extra
  }
}

resource "aws_ecr_lifecycle_policy" "images" {
  for_each   = aws_ecr_repository.images
  repository = each.value.name

  policy = jsonencode({
    rules = [{
      rulePriority = 1
      description  = "keep the last ${var.ecr_keep_images} images"
      selection    = { tagStatus = "any", countType = "imageCountMoreThan", countNumber = var.ecr_keep_images }
      action       = { type = "expire" }
    }]
  })
}
