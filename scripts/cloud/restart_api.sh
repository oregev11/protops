#!/usr/bin/env bash
# Ship a new image to a running API host WITHOUT replacing the host: push the image, re-point :latest, then ask the
# host (over SSM, no ssh) to pull it and restart the API. Terraform is not involved; the hub's settings are re-read from SSM too.
#
#   scripts/cloud/restart_api.sh aws --env protops_aws.env   # push the runner image from this checkout, then restart the API (cents: nothing is rented)
#   SKIP_PUSH=1 scripts/cloud/restart_api.sh aws --env protops_aws.env   # only restart (the image is already in ECR)
set -euo pipefail
source "$(dirname "$0")/lib.sh"
help_if_asked "$@"

take_env_flag "$@"; set -- "${ARGS[@]}"
require_env_flag   # before anything else touches AWS or Docker
[ "${1:-aws}" = aws ] || fail "only 'aws' is supported (got '$1')"
need aws docker
load_hub_env
whoami_aws

if [ "${SKIP_PUSH:-}" != 1 ]; then
  step "1/3 push the runner image and point :latest at it"
  push_runner_image
else
  log "SKIP_PUSH=1: using the image already in ECR"
fi

step "2/3 find the API host"
HOST="$(aws ec2 describe-instances --region "$AWS_REGION" --filters "Name=tag:Name,Values=protops-api-host" "Name=instance-state-name,Values=running" \
  --query 'Reservations[0].Instances[0].InstanceId' --output text)"
[ -n "$HOST" ] && [ "$HOST" != None ] || fail "no running instance named protops-api-host in $AWS_REGION"
log "API host $HOST"

step "3/3 ask it to pull the image and restart the API (protops-api-up, over SSM)"
COMMAND_ID="$(aws ssm send-command --region "$AWS_REGION" --instance-ids "$HOST" --document-name AWS-RunShellScript \
  --parameters 'commands=["/usr/local/bin/protops-api-up 2>&1 | tail -20"]' --query Command.CommandId --output text)"
aws ssm wait command-executed --region "$AWS_REGION" --command-id "$COMMAND_ID" --instance-id "$HOST" || true
aws ssm get-command-invocation --region "$AWS_REGION" --command-id "$COMMAND_ID" --instance-id "$HOST" \
  --query '[Status,StandardOutputContent,StandardErrorContent]' --output text >&2
for _ in $(seq 1 30); do curl -fsS -m 5 "$PROTOPS_API_URL/api/health" >/dev/null 2>&1 && { log "the API answers: $PROTOPS_API_URL"; exit 0; }; sleep 2; done
fail "the API did not answer at $PROTOPS_API_URL/api/health after the restart"
