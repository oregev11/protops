#!/usr/bin/env bash
# 03 · Score every mutant with ESM-2 masked marginals, one protops run per domain.
#
# Why one run per domain: `esm2` takes the wild type as a RUN parameter
# (`--param wildtype=<seq>`), and every item in the run is compared against that one sequence.
# Domains have different wild types, so they cannot share a run.
#
# Why that is still cheap: in masked-marginal mode the wild type's passes run ONCE per run (one
# forward pass per residue) and then every mutant of that domain is a table lookup. The GPU bill
# scales with the domains' total LENGTH (~2,431 residues), not with the 134,537 mutations.
#
# In practice VM start-up (~4-5 min) dominates the ~1 min of compute, so runners are started in
# parallel batches.
#
# Re-runnable: a domain already recorded in data/runs.tsv is not resubmitted, and a domain whose
# scores are already downloaded is not re-fetched. Delete the relevant lines/files to redo one.
set -euo pipefail

STEP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$STEP_DIR/../../.." && pwd)"
PICK_DIR="$STEP_DIR/../02_pick_domains/data"
cd "$REPO_ROOT"

PROTOPS="$REPO_ROOT/bin/protops"
RUNS_TSV="$STEP_DIR/data/runs.tsv"
# How many runners to start at once. `runner start` holds a blocking HTTP call open for the whole
# 4-5 minutes its cloud VM takes to boot, so this is really "how many blocking calls the API is
# asked to hold at the same time". Measured here: 8 exhausts it — the calls fail after ~4m20s with
# "can't reach the API ... The read operation timed out" and the runs stay queued with no runner.
# 3 is reliable. Raise it only if the API learns to return as soon as the launcher accepts the job.
BATCH="${BATCH:-3}"
GPU="${GPU:-T4}"             # models/esm2/README.md "## Hardware": masked+wildtype peaks ~2.8 GB

mkdir -p "$STEP_DIR/data" "$STEP_DIR/plots"
touch "$RUNS_TSV"

echo "=== 03 · ESM-2 masked-marginal scoring ================================="
echo "repo      : $REPO_ROOT"
echo "domains   : $PICK_DIR/wildtypes.fasta"
echo "gpu       : $GPU (g4dn.xlarge, ~0.53 USD/h) · batch size $BATCH"
echo "runs file : $RUNS_TSV"
echo

# ---------------------------------------------------------------- 1. submit one run per domain
echo "--- [1/3] submitting one run per domain (queued only, nothing spends yet) ---"
# wildtypes.fasta alternates: >NAME then the sequence.
while read -r header && read -r seq; do
  dom="${header#>}"
  if grep -qP "^${dom}\t" "$RUNS_TSV"; then
    echo "    $dom: already submitted ($(grep -P "^${dom}\t" "$RUNS_TSV" | cut -f2)), skipping"
    continue
  fi
  fasta="$PICK_DIR/mutants/${dom}.fasta"
  n=$(( $(wc -l < "$fasta") / 2 ))
  printf "    %-8s %5d mutants, wild type %3d residues ... " "$dom" "$n" "${#seq}"
  out=$("$PROTOPS" run submit --model esm2 --task score \
          --sequences "$fasta" \
          --param mode=masked --param "wildtype=$seq" \
          --gpu "$GPU" 2>&1)
  run_id=$(grep -oP 'RUN-\d+' <<<"$out" | head -1)
  if [[ -z "$run_id" ]]; then
    echo "FAILED"; echo "$out" | sed 's/^/        /'; exit 1
  fi
  echo "$run_id"
  printf '%s\t%s\n' "$dom" "$run_id" >> "$RUNS_TSV"
done < "$PICK_DIR/wildtypes.fasta"
echo "    submitted: $(wc -l < "$RUNS_TSV") domains total"
echo

# ---------------------------------------------------------------- 2. start runners in batches
echo "--- [2/3] starting runners in parallel batches of $BATCH ---"
echo "    (a cloud VM takes 4-6 min to appear; compute itself is ~1 min per domain)"
pending=()
while IFS=$'\t' read -r dom run_id; do
  [[ -s "$STEP_DIR/data/${run_id}_${dom}_scores.csv" ]] && continue   # already downloaded
  status=$("$PROTOPS" run status "$run_id" 2>/dev/null | awk '/^status:/{print $2}')
  if [[ "$status" == "succeeded" ]]; then
    echo "    $dom ($run_id): already succeeded"
    continue
  fi
  pending+=("${dom}:${run_id}")
done < "$RUNS_TSV"

echo "    ${#pending[@]} runs still need a runner"
i=0
while (( i < ${#pending[@]} )); do
  slice=("${pending[@]:i:BATCH}")
  echo
  echo "    --- batch $(( i / BATCH + 1 )): ${#slice[@]} runs ---"
  pids=()
  for entry in "${slice[@]}"; do
    dom="${entry%%:*}"; run_id="${entry##*:}"
    (
      "$PROTOPS" runner start --run "$run_id" >"$STEP_DIR/data/.${run_id}.start.log" 2>&1
      "$PROTOPS" run wait "$run_id"           >"$STEP_DIR/data/.${run_id}.wait.log"  2>&1
    ) &
    pids+=($!)
    echo "        $dom $run_id started in background (pid ${pids[-1]})"
  done
  fails=0
  for p in "${pids[@]}"; do wait "$p" || fails=$(( fails + 1 )); done
  echo "        batch done ($fails of ${#slice[@]} returned non-zero)"
  i=$(( i + BATCH ))
done
echo

# ---------------------------------------------------------------- 3. download every result
echo "--- [3/3] downloading results ---"
ok=0; bad=0
while IFS=$'\t' read -r dom run_id; do
  out="$STEP_DIR/data/${run_id}_${dom}_scores.csv"
  if [[ -s "$out" ]]; then
    echo "    $dom: already have $(basename "$out")"
    ok=$(( ok + 1 )); continue
  fi
  status=$("$PROTOPS" run status "$run_id" 2>/dev/null | awk '/^status:/{print $2}')
  if [[ "$status" != "succeeded" ]]; then
    echo "    $dom ($run_id): status=$status — NOT downloaded"
    bad=$(( bad + 1 )); continue
  fi
  "$PROTOPS" run result "$run_id" --format csv --out "$out" >/dev/null
  echo "    $dom: $(( $(wc -l < "$out") - 1 )) scored -> $(basename "$out")"
  ok=$(( ok + 1 ))
done < "$RUNS_TSV"
rm -f "$STEP_DIR"/data/.RUN-*.log
echo
echo "    downloaded $ok domains, $bad not ready"
echo

echo "--- analysis ---"
if [[ -f "$STEP_DIR/analyze.py" ]]; then
  pipenv run python -I "$STEP_DIR/analyze.py" --step-dir "$STEP_DIR"
else
  echo "    analyze.py not written yet — scoring is done, run this script again to analyse"
fi
echo
echo "=== done · read step.md ================================================"
