#!/usr/bin/env bash
# Run a built model image and walk the 4-endpoint contract:
# /health, /metadata, POST /run with two sample sequences, then /results until done, and
# print what the model returned: for `score`, each input sequence with its scores; for
# `generate`, each new sequence with the input it came from.
#
# Usage:     scripts/smoke_model.sh <model> [port] [task]
# Arguments:
#   <model>  required. The model's folder name under models/, e.g. mock_model. Runs the image
#            protops-model-<model>:latest, so build it first with scripts/build_model.sh.
#   [port]   optional. The host port to expose the container on (default 8790).
#   [task]   optional. Which of the model's tasks to run (default: the first one /metadata lists).
# Output:    the results table on stdout (one line per result); everything else is logged.
# Exit code: 0 if the contract behaves, non-zero otherwise. The container is always stopped.
# Env:       SMOKE_STRUCTURE=<file.pdb> attaches that structure to every sample item (for models that need
#            a backbone, e.g. esm_if). SMOKE_HEALTH_WAIT=<seconds> (default 10) for models slow to load.
# Logging:   every step and every /results poll is logged to stderr; VERBOSE=1 also traces each command.
# Example:   scripts/smoke_model.sh mock_model 8791 generate
#            SMOKE_STRUCTURE=tests/protops_catalog/fixtures/pdb_1CRN.pdb SMOKE_HEALTH_WAIT=120 \
#              scripts/smoke_model.sh esm_if 8792 generate
set -euo pipefail
source "$(dirname "$0")/lib.sh"
help_if_asked "$@"
name="${1:?usage: $0 <model> [port]  (a folder name under models/, e.g. mock_model)}"
port="${2:-8790}"
task="${3:-}"
image="protops-model-${name//_/-}:latest"
url="http://localhost:$port"
ITEMS='[{"item_id":"a","sequence":"MKTAYIAK"},{"item_id":"b","sequence":"GGGG"}]'
if [ -n "${SMOKE_STRUCTURE:-}" ]; then  # JSON-escape the PDB text with python3 (always on dev machines; jq isn't)
    ITEMS="$(python3 -c 'import json, sys; items = json.loads(sys.argv[1]); text = open(sys.argv[2]).read()
print(json.dumps([dict(item, structure=text, structure_format="pdb") for item in items]))' "$ITEMS" "$SMOKE_STRUCTURE")"
fi

# JSON is read with python3 rather than jq: python3 is always on dev machines, jq isn't.
results_file="$(mktemp)"   # every result, one JSON object per line, for the summary at the end

step "starting container"
log "image: $image"
log "port:  $port -> 8000"
cid="$(docker run -d --rm -p "$port:8000" "$image")"
log "container ${cid:0:12} started"
trap 'log "stopping container ${cid:0:12}"; docker stop "$cid" >/dev/null; rm -f "$results_file"' EXIT

health_wait="${SMOKE_HEALTH_WAIT:-10}"   # seconds; a real model loading weights on CPU needs more (esm_if: ~60)
step "waiting for GET /health (up to ${health_wait}s)"
started=$SECONDS
for _ in $(seq 1 $((health_wait * 5))); do curl -sf "$url/health" >/dev/null && break; sleep 0.2; done
curl -sf "$url/health" >/dev/null || fail "no /health answer after ${health_wait}s. A model that loads weights first may just be slow: retry with SMOKE_HEALTH_WAIT=<seconds> (esm_if: 120). Container logs: docker logs ${cid:0:12}"
log "healthy after $((SECONDS - started))s: $(curl -sf "$url/health")"

step "GET /metadata"
metadata="$(curl -sf "$url/metadata")"
while IFS= read -r line; do log "$line"; done < <(python3 -c '
import json, sys
m = json.load(sys.stdin)
steps = [e["step"] + "".join(f" {k}={v}" for k, v in e.items() if k != "step") for e in m.get("prep", [])]
print("model:   ", m["name"], m["version"], "(contract v%s)" % m["contract_version"])
print("tasks:   ", ", ".join(m["tasks"]))
print("bleaching recipe:", " -> ".join(steps) or "(none)")' <<<"$metadata")
if [ -z "$task" ]; then
    task="$(python3 -c 'import json, sys; print(json.load(sys.stdin)["tasks"][0])' <<<"$metadata")"
    log "no task given: running the first one the model declares, $task"
fi
BATCH="{\"task\":\"$task\",\"items\":$ITEMS,\"params\":{}}"

step "POST /run, task $task"
while IFS= read -r line; do log "$line"; done < <(python3 -c '
import json, sys
for item in json.loads(sys.argv[1]):
    structure = item.get("structure")
    extra = " + structure (%d PDB lines from %s)" % (len(structure.splitlines()), sys.argv[2]) if structure else ""
    print("input %s: %s%s" % (item["item_id"], item["sequence"], extra))' "$ITEMS" "${SMOKE_STRUCTURE:-}")
code="$(curl -s -o /dev/null -w '%{http_code}' -X POST "$url/run" -H 'content-type: application/json' -d "$BATCH")"
log "HTTP $code"
[ "$code" = 202 ] || fail "expected 202 from POST /run, got $code"

step "polling GET /results until done (up to 50 polls)"
# JSON is parsed with python3 rather than jq: python3 is always on dev machines, jq isn't.
cursor=0
for poll in $(seq 1 50); do
  page="$(curl -sf "$url/results?since=$cursor")"
  python3 -c 'import json, sys; [print(json.dumps(i)) for i in json.load(sys.stdin)["items"]]' <<<"$page" >>"$results_file"
  read -r next items produced done <<<"$(python3 -c '
import json, sys
p = json.load(sys.stdin)
print(p["next_cursor"], len(p["items"]), p["produced_count"], p["done"])' <<<"$page")"
  log "poll $poll: since=$cursor -> items=$items produced=$produced next=$next done=$done"
  cursor="$next"
  if [ "$done" = True ]; then
    step "results ($task, $cursor from $image)"
    python3 - "$task" "$results_file" "$ITEMS" <<'PY'
import json, sys

def short(seq):
    return seq if len(seq) <= 70 else f"{seq[:67]}... ({len(seq)} aa)"

task, path = sys.argv[1], sys.argv[2]
inputs = {i["item_id"]: i.get("sequence") or "" for i in json.loads(sys.argv[3])}  # outputs name inputs by id
for line in open(path):
    r = json.loads(line)
    key = r.get("item_id") or r.get("parent_id")
    if r.get("status") == "error":
        print(f"{key}: ERROR {r.get('error')}")
    elif task == "generate":
        extra = "  + structure" if r.get("structure") else ""
        parent = f"{key} ({short(inputs.get(key, ''))})" if key else "(no input)"
        print(f"{parent} -> {short(r.get('sequence') or '')}{extra}")
    else:
        scores = "  ".join(f"{s['metric']}={s['value']:.4g}" for s in r.get("scores", []))
        print(f"{key}: {short(r.get('sequence') or inputs.get(key, ''))}  {scores}")
PY
    step "done"
    log "OK: $image honours the contract ($cursor results)"
    exit 0
  fi
  sleep 0.2
done
fail "/results never reported done after 50 polls (last cursor $cursor)"
