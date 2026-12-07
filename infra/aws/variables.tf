variable "region" {
  description = "AWS region of the cloud hub and the GPU VMs. No default on purpose: scripts/cloud/*.sh pass it from AWS_REGION or --region"
  type        = string
}

variable "name" {
  description = "Prefix of every resource name"
  type        = string
  default     = "protops"
}

variable "allowed_cidrs" {
  description = "Who may psql the DB and ssh to the GPU VMs (an admin): your public IP as x.x.x.x/32. Empty = nobody from outside (only the API host reaches the DB). scripts/cloud/allow-my-ip.sh updates it."
  type        = list(string)
  default     = []

  validation {
    condition     = alltrue([for cidr in var.allowed_cidrs : can(cidrhost(cidr, 0))]) && !contains(var.allowed_cidrs, "0.0.0.0/0")
    error_message = "allowed_cidrs must be valid CIDRs, and never 0.0.0.0/0 (the DB must not be open to the internet)."
  }
}

variable "vpc_cidr" {
  description = "Address range of the protops VPC"
  type        = string
  default     = "10.42.0.0/16"
}

variable "force_destroy_storage" {
  description = "Let `terraform destroy` delete the bucket even when it holds objects (run data is lost). Off: destroy stops and tells you; scripts/cloud/destroy.sh empties it only after you confirm."
  type        = bool
  default     = false
}

variable "db_instance_class" {
  description = "RDS instance class: the smallest that works (about $12/month)"
  type        = string
  default     = "db.t4g.micro"
}

variable "db_storage_gb" {
  type    = number
  default = 20
}

variable "db_backup_days" {
  description = "Days of RDS automated backups kept (0 turns them off)"
  type        = number
  default     = 7
}

variable "db_deletion_protection" {
  description = "Refuse to delete the DB until this is turned off (leave off for a lab hub you tear down with destroy.sh)"
  type        = bool
  default     = false
}

variable "db_skip_final_snapshot" {
  description = "false: destroy leaves a final snapshot `protops-final` (cents/month until you delete it). true: destroy leaves nothing."
  type        = bool
  default     = false
}

variable "ecr_repositories" {
  description = "Image repositories to create: the runner image and the models you push. `protops images push <model>` needs its repo to exist."
  type        = list(string)
  default     = ["protops", "protops-model-mock-model", "protops-model-esm-if", "protops-model-esm2"]
}

variable "ecr_keep_images" {
  description = "Images kept per repository (older ones expire)"
  type        = number
  default     = 20
}

variable "monthly_budget_usd" {
  description = "AWS Budgets alarm: email at 80% actual and 100% forecast of this amount (the whole account's monthly bill)"
  type        = number
  default     = 50
}

variable "budget_email" {
  description = "Who the budget alarm emails. Empty: no alarm is created (set it before you rent GPUs)"
  type        = string
  default     = ""
}

variable "api_domain" {
  description = "The DNS name of the API (an A record you create that points at `api_host_ip`): cloud VMs call https://<api_domain>, and Caddy gets its certificate for it. Empty (default): <elastic-ip-with-dashes>.sslip.io, a free name that needs no record."
  type        = string
  default     = ""
}

variable "api_instance_type" {
  description = "EC2 type of the API host (x86, so it can run the same image as the GPU VMs). t3.medium (4 GB) is about $30/month. t3.small (2 GB) is too small: the API plus SkyPilot's local server get OOM-killed while a job is launched (."
  type        = string
  default     = "t3.medium"
}

variable "max_nodes" {
  description = "Cost guard: most VMs one start may rent (PROTOPS_MAX_NODES on the API)"
  type        = number
  default     = 4
}

variable "max_concurrent_starts" {
  description = "Runner starts the API handles at once (PROTOPS_MAX_CONCURRENT_STARTS): each holds an API thread for minutes; the rest get 429 and the CLI waits"
  type        = number
  default     = 3
}

variable "max_lifetime" {
  description = "Cost guard: longest a rented VM's runner lives (PROTOPS_MAX_LIFETIME on the API)"
  type        = string
  default     = "6h"
}

variable "vm_ssh_cidrs" {
  description = "Who may reach port 22 of the VMs SkyPilot rents. SkyPilot connects by public address from the API host and from its jobs controller, whose address changes every time it is created, so only an open range works (SkyPilot's own security group is open too; the VMs accept only its generated key). Narrow it when you pin the controller."
  type        = list(string)
  default     = ["0.0.0.0/0"]
}
