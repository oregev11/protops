#!/usr/bin/env bash
# Test all four RFdiffusion modes end to end on the cloud hub's GPU, then write a report.
#
#   examples/rfdiffusion/test_modes.sh                # all four, one after the other (a T4 VM each: ~10 min and ~$0.05 per mode)
#   examples/rfdiffusion/test_modes.sh binder         # only one mode
#
# Needs: `protops login` to the hub, the image shipped (`protops build rfdiffusion && protops images push rfdiffusion`), aws CLI.
# For each mode: submit a run of 2 designs -> wait -> list the STR-n it made -> download the PDBs -> verify_mode.py checks them.
# Output: data/rfdiffusion/modes/<mode>/*.pdb + structures.png, and report.md / report.html (what ran, what was checked, PASS/FAIL, pictures).
set -euo pipefail
cd "$(dirname "$0")/../.."
export PATH="$PWD/bin:$PATH"

UBQ=examples/alphafold2/1ubq.pdb                      # ubiquitin, 76 residues: the input of the three structure modes
OUT=data/rfdiffusion/modes
N=2                                                    # designs per mode
MODES=("$@"); [[ $# -gt 0 ]] || MODES=(unconditional partial_diffusion motif_scaffolding binder)

# The four cases. Keep the contigs/hotspots in step with verify_mode.py (it checks what they ask for).
# Each is: <input flags> -- <--param ...>
declare -A INPUT PARAMS
G100=$(printf 'G%.0s' $(seq 1 100))
INPUT[unconditional]="--sequences seq:$G100"            # only the LENGTH (100) of this sequence is used
PARAMS[unconditional]="--param mode=unconditional"
INPUT[partial_diffusion]="--structures $UBQ"
PARAMS[partial_diffusion]="--param mode=partial_diffusion --param partial_T=20"      # noise 20 of 50 steps, then denoise
INPUT[motif_scaffolding]="--structures $UBQ"
PARAMS[motif_scaffolding]="--param mode=motif_scaffolding --param contigs=15-25/A23-34/15-25"   # keep the helix A23-34
INPUT[binder]="--structures $UBQ"
PARAMS[binder]="--param mode=binder --param contigs=A1-76/0\ 40-60 --param hotspot_res=A8,A44,A68"  # a 40-60 residue chain on ubiquitin

newest_structure() { aws s3 ls "$BUCKET/structures/" | grep -o 'STR-[0-9]*' | sed 's/STR-//' | sort -n | tail -n 1; }
new_structures() {   # <after this number> <input handle to skip>: the handles created since, oldest first
  aws s3 ls "$BUCKET/structures/" | grep -o 'STR-[0-9]*' | sed 's/STR-//' | sort -n | awk -v b="$1" '$1 > b' | sed 's/^/STR-/' | grep -v -x "${2:-none}"
}

BUCKET=$(protops whoami | awk '/^storage:/ {print $2}')
echo "== hub: $(protops whoami | awk '/^API:/ {print $2}')   bucket: $BUCKET"
mkdir -p "$OUT"; : > "$OUT/results.jsonl"

for MODE in "${MODES[@]}"; do
  echo; echo "== [$MODE] submitting $N designs"
  START=$(date +%s)
  BEFORE=$(newest_structure)       # outputs are the STR-n created after this one (see below)
  # shellcheck disable=SC2086
  RUN=$(eval protops run submit --model rfdiffusion --task generate ${INPUT[$MODE]} ${PARAMS[$MODE]} \
        --param num_samples=$N --gpu T4 --start-runner | grep -o 'RUN-[0-9]*' | head -n 1)
  echo "== [$MODE] $RUN: waiting (4-6 min for the VM, then the diffusion)"
  STATUS=$(protops run wait "$RUN" | tail -n 1) || true
  SECS=$(( $(date +%s) - START ))
  echo "== [$MODE] $RUN: $STATUS (${SECS}s)"

  mkdir -p "$OUT/$MODE"; rm -f "$OUT/$MODE"/*.pdb
  protops run result "$RUN" --format csv > "$OUT/$MODE/result.csv" || true
  # The result's `structure` column is empty on a hub whose API is older than this branch, so the outputs are found in the
  # bucket instead: the N newest structures made after the submit, minus the input structure the run was given.
  PARENT=$(tail -n +2 "$OUT/$MODE/result.csv" | cut -d, -f2 | grep -o 'STR-[0-9]*' | head -n 1 || true)
  for S in $(new_structures "$BEFORE" "$PARENT" | head -n $N); do
    aws s3 cp --only-show-errors "$BUCKET/structures/$S.pdb" "$OUT/$MODE/$S.pdb"
  done
  INPUT_FLAG=(); [[ $MODE != unconditional ]] && INPUT_FLAG=(--input "$UBQ")
  set +e
  pipenv run python examples/rfdiffusion/verify_mode.py "$MODE" "$OUT/$MODE"/STR-*.pdb "${INPUT_FLAG[@]}" --expected $N | tee "$OUT/$MODE/verify.txt"
  set -e
  python3 - "$MODE" "$RUN" "$STATUS" "$SECS" "$OUT/$MODE/verify.txt" "${PARAMS[$MODE]}" >> "$OUT/results.jsonl" <<'EOF'
import json, sys
mode, run, status, secs, path, params = sys.argv[1:]
line = [l for l in open(path) if l.startswith("RESULT ")]
result = json.loads(line[-1][7:]) if line else {"mode": mode, "passed": False, "checks": [[False, "no backbones came back"]]}
print(json.dumps({**result, "run": run, "status": status, "seconds": int(secs), "params": params}))
EOF
done

echo; echo "== report"
pipenv run python examples/rfdiffusion/render_structures.py "$OUT" --input "$UBQ"        # a picture per mode: structures.png
python3 examples/rfdiffusion/make_report.py "$OUT/results.jsonl" --html "$OUT/report.html" > "$OUT/report.md"
cat "$OUT/report.md"
