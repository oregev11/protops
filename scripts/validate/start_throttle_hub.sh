#!/usr/bin/env bash
# Check the start throttle against a real hub: start N mock runs at once, see that the API only starts
# PROTOPS_MAX_CONCURRENT_STARTS at a time (the rest wait on 429), and that the API host stays healthy.
#
#   scripts/validate/start_throttle_hub.sh --env protops_aws.env            # 6 runs on CPU VMs, about $0.3
#   RUNS=4 scripts/validate/start_throttle_hub.sh --env protops_aws.env
#
# Needs: the build with the throttle deployed on the hub (scripts/cloud/restart_api.sh aws --env FILE), the mock model image in ECR,
# `pip install "skypilot[aws]"` is NOT needed (the API rents the VMs). Cancels every run it made, however it ends.
# Writes the logs to $OUT (default: ./start_throttle_hub_logs).
set -euo pipefail
source "$(dirname "$0")/../cloud/lib.sh"
help_if_asked "$@"
take_env_flag "$@"; set -- "${ARGS[@]}"
require_env_flag
need aws
load_hub_env
whoami_aws

RUNS="${RUNS:-6}"; OUT="${OUT:-./start_throttle_hub_logs}"; mkdir -p "$OUT"
protops() { (cd "$REPO" && PYTHONPATH=src pipenv --quiet run python -m protops_cli "$@"); }
HOST_SH="$REPO/scripts/cloud/host.sh"

step "0/5 baseline: the API host before the burst"
"$HOST_SH" 'free -m | sed -n 1,2p; echo threads: $(ps -eLf | wc -l); docker ps --format "{{.Names}} {{.Status}}"' 2>&1 | tail -6 | tee "$OUT/host_before.txt"

step "1/5 submit $RUNS mock runs (nothing is rented yet)"
FASTA="$(mktemp --suffix=.fasta)"; printf '>a\nMKTAYIAK\n>b\nGGSSAAKL\n' > "$FASTA"
MODEL_DIGEST="$(aws ecr describe-images --region "$AWS_REGION" --repository-name protops-model-mock-model \
  --query 'sort_by(imageDetails[?imageTags], &imagePushedAt)[-1].imageDigest' --output text)"
[ -n "$MODEL_DIGEST" ] && [ "$MODEL_DIGEST" != None ] || fail "no mock model image in ECR"
RUN_IDS=()
for i in $(seq 1 "$RUNS"); do
  RUN_IDS+=("$(protops run submit --model "$PROTOPS_REGISTRY/protops-model-mock-model@$MODEL_DIGEST" --task score --sequences "$FASTA" \
    --param delay_s=60 | head -1 | cut -d' ' -f1)")
done
log "runs: ${RUN_IDS[*]}"
trap 'step "cleanup: cancelling ${RUN_IDS[*]}"; for r in "${RUN_IDS[@]}"; do protops run cancel "$r" >/dev/null 2>&1 || true; done' EXIT

step "2/5 start all $RUNS runners at the same moment"
T0=$(date +%s)
for r in "${RUN_IDS[@]}"; do
  ( protops runner start --run "$r" --max-lifetime 30m > "$OUT/start_$r.log" 2>&1; echo "exit=$? after $(( $(date +%s) - T0 ))s" >> "$OUT/start_$r.log" ) &
done
sleep 90
step "3/5 while they start: the API host and the API's own log (429s)"
"$HOST_SH" 'free -m | sed -n 1,2p; echo threads: $(ps -eLf | wc -l); docker logs --since 5m protops-api 2>&1 | grep -c " 429 " | sed "s/^/429 answers in the API log: /"; docker exec protops-api sky jobs queue 2>&1 | tail -12' 2>&1 | tail -20 | tee "$OUT/host_during.txt"
wait
step "4/5 results"
grep -h "exit=" "$OUT"/start_RUN-*.log | sort | uniq -c
echo "starts that waited for a slot: $(grep -l 'waiting .*free slot' "$OUT"/start_RUN-*.log | wc -l) of $RUNS"
echo "wall time: $(( $(date +%s) - T0 ))s"
step "5/5 the API host afterwards"
"$HOST_SH" 'free -m | sed -n 1,2p; echo threads: $(ps -eLf | wc -l)' 2>&1 | tail -4 | tee "$OUT/host_after.txt"
