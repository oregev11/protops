#!/usr/bin/env bash
# Let THIS machine's public IP reach the cloud hub's DB and ssh to its GPU VMs, then drop the old ones.
#
#   scripts/cloud/allow-my-ip.sh --region us-east-2   # detect my IP, make it the only allowed one (or export AWS_REGION once)
#   scripts/cloud/allow-my-ip.sh 203.0.113.7/32 198.51.100.0/24   # exactly these (e.g. the lab box too)
#   DRY_RUN=1 scripts/cloud/allow-my-ip.sh        # show what it would do
#
# It rewrites infra/aws/allowed_cidrs.auto.tfvars.json (git-ignored) and applies ONLY the security-group rules. Free.
set -euo pipefail
source "$(dirname "$0")/lib.sh"
help_if_asked "$@"

take_region_flag "$@"; set -- "${ARGS[@]}"   # --region R, or export AWS_REGION=R
require_region
need aws terraform curl
step "who am I in AWS?"
whoami_aws

step "which addresses to allow"
if [ "$#" -gt 0 ]; then
  CIDRS=("$@")
else
  CIDRS=("$(my_cidr)")
fi
log "allowed: ${CIDRS[*]}  (never 0.0.0.0/0: terraform refuses it)"

step "writing infra/aws/allowed_cidrs.auto.tfvars.json"
write_allowed_cidrs "${CIDRS[@]}"

step "applying the security-group rules only"
confirm "update the DB / ssh allow-list in this account?"
tf apply -input=false -auto-approve "-var=region=$AWS_REGION" \
  -target=aws_vpc_security_group_ingress_rule.db_from_cidrs -target=aws_vpc_security_group_ingress_rule.gpu_vm_ssh
log "done. Your admin access (psql with the database_url output, ssh to a VM) is allowed from ${CIDRS[*]}."
