#!/usr/bin/env bash
# Once per AWS account+region: the S3 bucket that holds Terraform's own state, and infra/aws/backend.hcl pointing at it.
#
#   scripts/cloud/bootstrap.sh aws            # create (or find) protops-tfstate-<account>-<region>, write backend.hcl
#   DRY_RUN=1 scripts/cloud/bootstrap.sh aws  # only say what it would do
#
# Costs cents a month (state files are a few KB). The state bucket is NOT managed by the terraform it holds, so `terraform destroy`
# leaves it; scripts/cloud/destroy.sh --state removes it too. Locking uses S3's native lockfile (no DynamoDB table).
set -euo pipefail
source "$(dirname "$0")/lib.sh"
help_if_asked "$@"

take_region_flag "$@"; set -- "${ARGS[@]}"
[ "${1:-aws}" = aws ] || fail "only 'aws' is supported (got '$1')"
need aws terraform
require_region; REGION="$AWS_REGION"

step "who am I in AWS?"
if [ "${DRY_RUN:-}" = 1 ]; then ACCOUNT="<account>"; log "DRY_RUN: skipping the AWS identity check"; else
  ACCOUNT="$(aws sts get-caller-identity --query Account --output text)" || fail "no working AWS credentials (aws configure / AWS_PROFILE)"
fi
BUCKET="protops-tfstate-$ACCOUNT-$REGION"
log "account $ACCOUNT, region $REGION -> state bucket $BUCKET"

step "creating the state bucket (if it isn't there)"
if [ "${DRY_RUN:-}" = 1 ]; then
  log "DRY_RUN: aws s3api create-bucket / put-bucket-versioning / put-bucket-encryption / put-public-access-block / put-bucket-tagging"
elif aws s3api head-bucket --bucket "$BUCKET" 2>/dev/null; then
  log "$BUCKET already exists: nothing to create"
else
  confirm "create s3://$BUCKET in $REGION (cents/month)?"
  if [ "$REGION" = us-east-1 ]; then aws s3api create-bucket --bucket "$BUCKET" >/dev/null
  else aws s3api create-bucket --bucket "$BUCKET" --create-bucket-configuration "LocationConstraint=$REGION" >/dev/null; fi
  aws s3api put-bucket-versioning --bucket "$BUCKET" --versioning-configuration Status=Enabled
  aws s3api put-bucket-encryption --bucket "$BUCKET" \
    --server-side-encryption-configuration '{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"AES256"}}]}'
  aws s3api put-public-access-block --bucket "$BUCKET" \
    --public-access-block-configuration BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
  aws s3api put-bucket-tagging --bucket "$BUCKET" --tagging 'TagSet=[{Key=project,Value=protops}]'
  log "created $BUCKET (versioned, encrypted, private)"
fi

step "writing infra/aws/backend.hcl"
if [ "${DRY_RUN:-}" = 1 ]; then log "DRY_RUN: would write bucket=$BUCKET region=$REGION key=protops/aws/terraform.tfstate"; else
  cat > "$INFRA/backend.hcl" <<EOF
bucket       = "$BUCKET"
key          = "protops/aws/terraform.tfstate"
region       = "$REGION"
encrypt      = true
use_lockfile = true
EOF
  cat "$INFRA/backend.hcl" >&2
fi
log "done. Next: scripts/cloud/apply.sh aws, or terraform -chdir=infra/aws init -backend-config=backend.hcl"
