#!/usr/bin/env bash
# Run one shell command ON the API host (over SSM: the host has no ssh), and print what it says. For looking inside:
#
#   scripts/cloud/host.sh 'docker exec protops-api sky jobs queue'        # SkyPilot's jobs: PENDING / STARTING / RUNNING / FAILED …
#   scripts/cloud/host.sh 'docker exec protops-api sky jobs logs 3 --no-follow | tail -40'   # what a job's VM script said (job id from the queue)
#   scripts/cloud/host.sh 'docker logs --tail 40 protops-api'            # the API's own log
#   scripts/cloud/host.sh 'free -m; docker ps'                            # memory and containers
#
# Reads nothing secret by itself and changes nothing unless the command you give it does. Needs: aws credentials, the host running.
set -euo pipefail
source "$(dirname "$0")/lib.sh"
help_if_asked "$@"

take_region_flag "$@"; set -- "${ARGS[@]}"
[ $# -ge 1 ] || fail "usage: scripts/cloud/host.sh '<shell command to run on the API host>'"
need aws
require_region

step "1/3 find the API host in $AWS_REGION"
HOST="$(aws ec2 describe-instances --region "$AWS_REGION" --filters "Name=tag:Name,Values=protops-api-host" "Name=instance-state-name,Values=running" \
  --query 'Reservations[0].Instances[0].InstanceId' --output text)"
[ -n "$HOST" ] && [ "$HOST" != None ] || fail "no running instance named protops-api-host in $AWS_REGION (AWS_REGION right? is the hub applied?)"
log "API host $HOST"

step "2/3 send the command (SSM Run Command)"
PARAMS="$(python3 -c 'import json, sys; print(json.dumps({"commands": [sys.argv[1]]}))' "$1")"
COMMAND_ID="$(aws ssm send-command --region "$AWS_REGION" --instance-ids "$HOST" --document-name AWS-RunShellScript \
  --parameters "$PARAMS" --query Command.CommandId --output text)"

step "3/3 wait for it and print the output"
STATUS=Pending
for _ in $(seq 1 100); do
  STATUS="$(aws ssm get-command-invocation --region "$AWS_REGION" --command-id "$COMMAND_ID" --instance-id "$HOST" --query Status --output text 2>/dev/null || echo Pending)"
  case "$STATUS" in Success|Failed|TimedOut|Cancelled) break ;; esac
  sleep 3
done
aws ssm get-command-invocation --region "$AWS_REGION" --command-id "$COMMAND_ID" --instance-id "$HOST" --query StandardOutputContent --output text
aws ssm get-command-invocation --region "$AWS_REGION" --command-id "$COMMAND_ID" --instance-id "$HOST" --query StandardErrorContent --output text >&2
log "command status: $STATUS"
[ "$STATUS" = Success ]
