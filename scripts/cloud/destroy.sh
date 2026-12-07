#!/usr/bin/env bash
# Remove the cloud hub and check nothing is still billing.
#
#   scripts/cloud/destroy.sh aws --region us-east-2   # (or export AWS_REGION=us-east-2 once) cancel SkyPilot jobs, empty the bucket, terraform destroy, then look for leftovers
#   scripts/cloud/destroy.sh aws --state    # …and delete Terraform's own state bucket too (last step, only if you are done for good)
#   DRY_RUN=1 scripts/cloud/destroy.sh aws
#
# DESTROYS THE DATABASE AND EVERY OBJECT IN THE BUCKET (run data, reports, logs). A final DB snapshot `protops-final` is kept by default
# (cents/month; delete it with `aws rds delete-db-snapshot` if you want nothing left). NOT RUN against a real account by the author.
set -euo pipefail
source "$(dirname "$0")/lib.sh"
help_if_asked "$@"

take_region_flag "$@"; set -- "${ARGS[@]}"
[ "${1:-aws}" = aws ] || fail "only 'aws' is supported (got '$1')"
STATE=0; [ "${2:-}" = --state ] && STATE=1
need aws terraform
# You say the region (AWS_REGION or --region) and it must be the hub's: a destroy in the wrong region once emptied and destroyed
# nothing while the hub kept billing. bootstrap.sh wrote the hub's region into backend.hcl, so a different one stops here.
require_region
HUB_REGION="$(backend_region)"
[ -z "$HUB_REGION" ] || [ "$AWS_REGION" = "$HUB_REGION" ] || fail "region $AWS_REGION, but this hub's state lives in $HUB_REGION (infra/aws/backend.hcl): use --region $HUB_REGION"

step "1/5 which account?"
log "region $AWS_REGION"
if [ "${DRY_RUN:-}" = 1 ]; then log "DRY_RUN: skipping the identity check"; else whoami_aws; fi
confirm "DESTROY the protops cloud hub in this account (DB, bucket contents, registry)?"

step "2/5 cancel running SkyPilot jobs and delete the VMs SkyPilot rented (GPU VMs first, then the jobs controller)"
# SkyPilot runs INSIDE the API container on the hub, and its state is there: a `sky` on this laptop knows nothing of these VMs, and
# they are not in Terraform's state, so a destroy that leaves them leaves them billing and holding the VPC. The order
# matters (measured): a GPU VM is deleted by the jobs controller, so the controller must outlive its jobs; `sky down -a` skips the
# controller, which `sky down` takes by exact name and only after typing 'delete'.
SKY_WAIT_S="${SKY_WAIT_S:-300}"
on_host() {   # run a shell script in the protops-api container, over SSM; it travels as base64 to survive the two shells in between
  "$(dirname "$0")/host.sh" "echo $(printf %s "$1" | base64 -w0) | base64 -d | docker exec -i protops-api sh"
}
SKY_IS_CONTROLLER='starts_with(to_string(Tags[?Key==`skypilot-cluster-name`]|[0].Value), `sky-jobs-controller`)'   # JMESPath; tests/infra runs it on sample data
skypilot_vms() {   # $1 = controller | gpu: instance ids of this kind
  local test="$SKY_IS_CONTROLLER"; [ "$1" = controller ] || test="!$SKY_IS_CONTROLLER"
  aws ec2 describe-instances --region "$AWS_REGION" --filters 'Name=instance-state-name,Values=pending,running,stopping,stopped' \
    'Name=tag-key,Values=skypilot-cluster-name' --query "Reservations[].Instances[?$test].InstanceId" --output text
}
wait_gone() {   # $1 = controller | gpu
  local left=""
  for _ in $(seq 1 $(( SKY_WAIT_S / 10 ))); do
    left="$(skypilot_vms "$1")"; [ -n "$left" ] || return 0
    log "waiting for the SkyPilot $1 VM(s) to terminate: $left"; sleep 10
  done
  fail "SkyPilot $1 VM(s) still there after ${SKY_WAIT_S}s: $left. They are not in Terraform's state: destroying the hub now would orphan them. Look: scripts/cloud/host.sh 'docker exec protops-api sky status'; or, if they are this hub's: aws ec2 terminate-instances --region $AWS_REGION --instance-ids $left"
}
SKY_JOBS='sky jobs cancel -a -y; sky down -a -y'
SKY_CONTROLLER='for c in $(sky status 2>/dev/null | awk "/^sky-jobs-controller-/ {print \$1}"); do echo delete | sky down "$c" -y; done'
if [ "${DRY_RUN:-}" = 1 ]; then
  log "DRY_RUN: on the API host, in the protops-api container: $SKY_JOBS"
  log "DRY_RUN: wait up to ${SKY_WAIT_S}s for the GPU VMs to terminate, then: $SKY_CONTROLLER"
  log "DRY_RUN: wait for no SkyPilot VM to be left, else stop before terraform destroy"
else
  on_host "$SKY_JOBS" || log "could not reach the API host (gone already? SSM down?): the AWS check below decides whether anything is left"
  wait_gone gpu
  on_host "$SKY_CONTROLLER" || log "could not tear the jobs controller down through the API host: the wait below decides"
  wait_gone controller
  log "no SkyPilot VM left"
fi

step "3/5 terraform destroy"
BUCKET="$( [ "${DRY_RUN:-}" = 1 ] && echo '<bucket>' || tf output -raw storage_bucket 2>/dev/null || true)"
if [ -n "$BUCKET" ] && [ "${DRY_RUN:-}" != 1 ]; then
  log "emptying s3://$BUCKET (terraform will not delete a bucket with data in it)"
  aws s3 rm "s3://$BUCKET" --recursive --region "$AWS_REGION" >/dev/null || true
fi
# RDS refuses to take its final snapshot `protops-final` when one with that name exists (a destroy -> apply -> destroy cycle): the old
# one is from the PREVIOUS teardown and is superseded by the one this destroy takes, so it goes first.
if [ "${DRY_RUN:-}" != 1 ] && aws rds describe-db-snapshots --region "$AWS_REGION" --db-snapshot-identifier protops-final >/dev/null 2>&1; then
  log "deleting the previous teardown's final snapshot protops-final (this destroy takes a new one)"
  aws rds delete-db-snapshot --region "$AWS_REGION" --db-snapshot-identifier protops-final >/dev/null
fi
tf destroy -input=false -auto-approve "-var=region=$AWS_REGION"   # one word, so no splitting can turn the value into a plan-file argument

step "4/5 nothing tagged project=protops may be left running or billing"
if [ "${DRY_RUN:-}" = 1 ]; then log "DRY_RUN: would list tagged instances, DBs, buckets, ECR repos, volumes"; else
  LEFT=0
  report() { if [ -n "$2" ]; then log "STILL THERE ($1): $2"; LEFT=1; else log "none ($1)"; fi; }
  report "EC2 instances" "$(aws ec2 describe-instances --region "$AWS_REGION" --filters 'Name=instance-state-name,Values=pending,running,stopping,stopped' 'Name=tag:project,Values=protops' --query 'Reservations[].Instances[].InstanceId' --output text)"
  report "SkyPilot VMs" "$(aws ec2 describe-instances --region "$AWS_REGION" --filters 'Name=instance-state-name,Values=pending,running,stopping,stopped' 'Name=tag-key,Values=skypilot-cluster-name' --query 'Reservations[].Instances[].InstanceId' --output text)"
  report "EBS volumes" "$(aws ec2 describe-volumes --region "$AWS_REGION" --filters 'Name=tag:project,Values=protops' --query 'Volumes[].VolumeId' --output text)"
  report "RDS instances" "$(aws rds describe-db-instances --region "$AWS_REGION" --query "DBInstances[?DBInstanceIdentifier=='protops'].DBInstanceIdentifier" --output text)"
  report "ECR repositories" "$(aws ecr describe-repositories --region "$AWS_REGION" --query 'repositories[?starts_with(repositoryName, `protops`)].repositoryName' --output text 2>/dev/null)"
  report "storage buckets" "$(aws s3api list-buckets --query 'Buckets[?starts_with(Name, `protops-storage-`)].Name' --output text)"
  [ "$LEFT" = 0 ] || fail "something tagged protops is still there (above): delete it by hand, it may be billing"
fi

step "5/5 Terraform's own state bucket"
if [ "$STATE" = 1 ] && [ "${DRY_RUN:-}" != 1 ]; then
  STATE_BUCKET="$(awk -F'"' '/^bucket/ {print $2}' "$INFRA/backend.hcl")"
  confirm "also delete the state bucket s3://$STATE_BUCKET (the state of the hub you just destroyed)?"
  aws s3 rb "s3://$STATE_BUCKET" --force --region "$AWS_REGION"
  rm -f "$INFRA/backend.hcl"
else log "kept s3://protops-tfstate-… (cents/month). Delete it with: scripts/cloud/destroy.sh aws --state"; fi
log "done."
