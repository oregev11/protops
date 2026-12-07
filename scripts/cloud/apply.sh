#!/usr/bin/env bash
# Create the cloud hub in YOUR AWS account: state bucket -> terraform apply -> protops_aws.env -> images in ECR.
#
#   [API_DOMAIN=api.yourdomain.com] BUDGET_EMAIL=you@example.com scripts/cloud/apply.sh aws   # ≈ $45/month while it exists (RDS + the API host)
#                                                  without API_DOMAIN the API is at <its Elastic IP>.sslip.io (free, no DNS record)
#   DRY_RUN=1 scripts/cloud/apply.sh aws                         # only print what it would do
#
# What it creates (infra/aws): VPC + security groups, the API host (EC2 + TLS), RDS Postgres, S3 bucket, IAM roles, ECR repos, SSM settings, a budget alarm.
# GPU VMs are NOT created here: SkyPilot rents them per run (scripts/cloud/smoke.sh), and they cost money only while a run needs them.
# Undo everything: scripts/cloud/destroy.sh aws.   Run against a real account (the mock run of setup.md C.3 works); another account may still hit a first-contact error.
set -euo pipefail
source "$(dirname "$0")/lib.sh"
help_if_asked "$@"

take_region_flag "$@"; set -- "${ARGS[@]}"
[ "${1:-aws}" = aws ] || fail "only 'aws' is supported (got '$1')"
need aws terraform docker curl
require_region

step "1/6 which account and region?"
if [ "${DRY_RUN:-}" = 1 ]; then log "DRY_RUN: skipping the identity check"; else whoami_aws; fi
log "region $AWS_REGION"
[ -n "${API_DOMAIN:-}" ] || log "no API_DOMAIN: the API will be reached at <its Elastic IP>.sslip.io (a free name that needs no DNS record)"
[ -n "${BUDGET_EMAIL:-}" ] || log "WARNING: no BUDGET_EMAIL: no AWS bill alarm will be created. Set it before renting GPUs."

step "2/6 Terraform's state bucket (once per account+region)"
"$(dirname "$0")/bootstrap.sh" aws
tf init -input=false -backend-config=backend.hcl -reconfigure >&2   # the bucket/region may have changed since the last init

step "3/6 who may psql the DB and ssh to the VMs (admin only; the API host reaches the DB by itself)"
if [ "${DRY_RUN:-}" = 1 ]; then log "DRY_RUN: would detect this machine's IP and write allowed_cidrs.auto.tfvars.json"
elif [ -f "$INFRA/allowed_cidrs.auto.tfvars.json" ]; then log "keeping the existing allow-list:"; cat "$INFRA/allowed_cidrs.auto.tfvars.json" >&2
else write_allowed_cidrs "$(my_cidr)"; fi

step "4/6 terraform plan (with one image repository per model in models/)"
write_ecr_repositories
TFVARS=(-var "region=$AWS_REGION" -var "budget_email=${BUDGET_EMAIL:-}" -var "api_domain=${API_DOMAIN:-}")
tf validate
tf plan -input=false "${TFVARS[@]}" -out=protops.tfplan

step "5/6 terraform apply (creates billable resources: the DB ≈ \$15/month, the API host ≈ \$30/month)"
confirm "apply this plan to the account above?"
tf apply -input=false protops.tfplan

step "6/6 settings file and runner image"
"$(dirname "$0")/env.sh" aws
if [ "${DRY_RUN:-}" = 1 ]; then log "DRY_RUN: would log in to ECR and run: protops images push runner"; else
  set -a; source "$ENV_FILE"; set +a
  push_runner_image
fi
if [ -n "${API_DOMAIN:-}" ]; then
  log "NEXT 1: create the DNS A record  $API_DOMAIN -> $( [ "${DRY_RUN:-}" = 1 ] && echo '<api_host_ip>' || tf output -raw api_host_ip )  (the API host migrates the DB and starts the API by itself)"
else
  log "NEXT 1: nothing to do for DNS: the API is at $( [ "${DRY_RUN:-}" = 1 ] && echo '<ip>.sslip.io' || tf output -raw api_url ) (the host migrates the DB and starts the API by itself, a few minutes)"
fi
log "NEXT 2: connect your terminal (below), push a model image (setup.md C.2.1), then scripts/cloud/smoke.sh aws --env protops_aws.env (cents), and scripts/cloud/destroy.sh aws when you are finished."

# Offer the login: the one thing left for the person who just built the hub. It needs the hub to answer, which takes a few minutes after
# the apply (the host migrates the DB and starts the API), so a failure here is not an error of this script.
LOGIN="protops login --from ${ENV_FILE#$PWD/}"
if [ "${DRY_RUN:-}" = 1 ] || [ "${YES:-}" = 1 ] || [ ! -t 0 ]; then
  log "connect this terminal when the hub answers:  $LOGIN"
else
  read -r -p "connect this terminal to the hub now ($LOGIN)? [y/N] " answer
  if [ "$answer" = y ]; then "$REPO/bin/protops" login --from "$ENV_FILE" || log "the hub is not ready yet: wait a few minutes, then run:  $LOGIN"
  else log "later:  $LOGIN"; fi
fi
