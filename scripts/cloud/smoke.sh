#!/usr/bin/env bash
# The cloud end to end, for cents: a tiny mock run on 2 spot GPU VMs, one VM reclaimed mid-run, every score still written once.
#
#   scripts/cloud/smoke.sh aws --env protops_aws.env   # needs: apply.sh done, protops_aws.env, `pip install "skypilot[aws]"`, the mock image pushed
#   DRY_RUN=1 scripts/cloud/smoke.sh aws --env protops_aws.env   # only print the plan
#
# Cost: 2 × T4 spot for ~10-15 minutes ≈ $0.15, plus the SkyPilot jobs controller VM (a small always-on-while-jobs VM). It prints a cost line at the end.
# K8: everything goes through the hub's API (PROTOPS_API_URL/KEY from protops_aws.env); the API host rents the VMs and holds the cost guards.
# Run it by hand before merging cloud PRs; never in CI. Everything it starts is cancelled on exit (trap), even on failure.
# Status: WRITTEN BUT NEVER RUN against AWS. The reclaim step (terminating one node's instance, never the jobs controller's) is the guess most likely to need fixing.
set -euo pipefail
source "$(dirname "$0")/lib.sh"
help_if_asked "$@"

take_env_flag "$@"; set -- "${ARGS[@]}"
require_env_flag   # before anything else touches AWS or Docker
[ "${1:-aws}" = aws ] || fail "only 'aws' is supported (got '$1')"
protops() { (cd "$REPO" && PYTHONPATH=src pipenv --quiet run python -m protops_cli "$@"); }
NODES=2
ITEMS=6

step "0/7 preconditions"
if [ "${DRY_RUN:-}" = 1 ]; then require_env_flag; log "DRY_RUN: skipping the checks"; else
  need aws docker
  load_hub_env
  whoami_aws
fi
log "guards are the API host's (PROTOPS_MAX_NODES, PROTOPS_MAX_LIFETIME, PROTOPS_MONTHLY_BUDGET_USD in SSM, infra/aws variables); this run asks for $NODES VMs and --max-lifetime 1h"
log "plan: submit a $ITEMS-item mock run (--gpu T4 --shards $NODES) -> $NODES spot VMs -> terminate one VM -> the run still finishes, every score once"
if [ "${DRY_RUN:-}" = 1 ]; then log "DRY_RUN: stopping here"; exit 0; fi

step "1/7 sequences and the run"
FASTA="$(mktemp)"; n=0
for seq in MKTAYIAK GGSSAAKL MVLSPADK MKVLAAGI MSTNPKPQ MAAGRRKL; do n=$((n + 1)); printf '>smoke_%s\n%s\n' "$n" "$seq"; done > "$FASTA"
# images are pushed under their commit, never :latest, so name the newest pushed one by its digest
MODEL_DIGEST="$(aws ecr describe-images --region "$AWS_REGION" --repository-name protops-model-mock-model \
  --query 'sort_by(imageDetails[?imageTags], &imagePushedAt)[-1].imageDigest' --output text)"
[ -n "$MODEL_DIGEST" ] && [ "$MODEL_DIGEST" != None ] || fail "no mock model image in ECR: scripts/build_model.sh mock_model && protops images push mock-model"
RUN="$(protops run submit --model "$PROTOPS_REGISTRY/protops-model-mock-model@$MODEL_DIGEST" --task score --sequences "$FASTA" \
        --param delay_s=20 --gpu T4 --shards "$NODES" | head -1 | cut -d' ' -f1)"
log "submitted $RUN (nothing is rented yet)"
trap 'step "cleanup: cancelling $RUN and its VMs"; protops run cancel "$RUN" || true' EXIT

step "2/7 rent $NODES spot VMs"
START=$(date +%s)
protops runner start --run "$RUN" --n-parallel "$NODES" --spot --max-lifetime 1h   # the API starts SkyPilot

step "3/7 wait until both VMs work on a shard"
for _ in $(seq 1 90); do
  [ "$(protops runners list --run "$RUN" --alive | grep -c 'RNR-')" -ge "$NODES" ] && break
  sleep 10
done
protops runners list --run "$RUN" --alive

step "4/7 simulate a spot reclaim: terminate one VM's instance"
# The SkyPilot jobs CONTROLLER is a VM too (sky-jobs-controller-…): never terminate it, only a node of our job.
INSTANCE="$(aws ec2 describe-instances --region "$AWS_REGION" \
  --filters "Name=instance-state-name,Values=running" "Name=tag-key,Values=skypilot-cluster-name" \
  --query "Reservations[].Instances[].[InstanceId, Tags[?Key=='skypilot-cluster-name']|[0].Value]" --output text \
  | awk '$2 !~ /^sky-jobs-controller/ {print $1}' | head -1)"
[ -n "$INSTANCE" ] || fail "found no SkyPilot instance to terminate (is the job running? sky jobs queue)"
log "terminating $INSTANCE (SkyPilot relaunches the node; its shard resumes elsewhere)"
aws ec2 terminate-instances --region "$AWS_REGION" --instance-ids "$INSTANCE" >/dev/null

step "5/7 the run still finishes"
wait_for_run "$RUN" 1800

step "6/7 every score exactly once"
EXPECTED=$((ITEMS * 2))    # the mock scores two metrics per item
GOT="$(protops run result "$RUN" --format csv | tail -n +2 | wc -l)"
log "scores written: $GOT (expected $EXPECTED)"
[ "$GOT" -eq "$EXPECTED" ] || fail "expected $EXPECTED scores once each, got $GOT"
protops run result "$RUN" --format csv | tail -n +2 | cut -d, -f1,2 | sort | uniq -d | grep . && fail "a score was written twice" || true

step "7/7 the bill, roughly"
MINUTES=$(( ($(date +%s) - START) / 60 ))
log "ran ${MINUTES} min on $NODES spot VMs: check the real cost in the AWS console (Cost Explorer, tag project=protops); the API host enforces its monthly budget"
protops runners list --run "$RUN"
log "OK. Now: scripts/cloud/destroy.sh aws when you are finished with the hub."
