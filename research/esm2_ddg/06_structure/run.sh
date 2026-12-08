#!/usr/bin/env bash
# 06 · Fold two domains with ESMFold and colour them by where ESM-2 is right and wrong.
#
# Why two domains and not one: step 04 found ESM-2's per-domain performance varies enormously
# (Spearman rho from -0.113 to +0.706 on singles). A single structure would show one case and
# invite the reader to generalise from it. We fold the best-behaved domain and a failing one and
# colour both the same way, so "where is the model wrong" has a control.
#
#     3DKM  72 residues  singles rho = +0.641   <- ESM-2 works here
#     2MCH  64 residues  singles rho = -0.113   <- ESM-2 is slightly BACKWARDS here
#
# Both go in ONE esmfold run: a run's cost is dominated by the 4-6 min VM start-up, not by the
# ~45 s of folding, so two sequences in one run costs the same as one.
#
# Hardware (models/esmfold/README.md "## Hardware"): ubiquitin, 76 residues, peaks at 8.1 GB on a
# T4 and folds in ~45 s. Both our sequences are SHORTER than that (72 and 64), so a
# T4 (16 GB, g4dn.xlarge, $0.53/h) is the smallest GPU that fits. Expected spend ~$0.05.
#
# Re-runnable: the run id is recorded in data/run.txt and reused; downloaded PDBs are not re-fetched.
set -euo pipefail

STEP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$STEP_DIR/../../.." && pwd)"
cd "$REPO_ROOT"

PROTOPS="$REPO_ROOT/bin/protops"
PICK_DIR="$STEP_DIR/../02_pick_domains/data"
SCORES="$STEP_DIR/../03_esm2_score/data/scored_mutations.csv"
GPU="${GPU:-T4}"
DOMAINS=(3DKM 2MCH)

mkdir -p "$STEP_DIR/data" "$STEP_DIR/plots" "$STEP_DIR/pymol" "$STEP_DIR/data/structures"

echo "=== 06 · Structure: where on the protein is ESM-2 wrong? ==============="
echo "domains : ${DOMAINS[*]}  (one well-predicted, one failing)"
echo "gpu     : $GPU (g4dn.xlarge, ~0.53 USD/h) — one run, both sequences"
echo

# ------------------------------------------------- 1. gather this step's own inputs
# A step never reads another step's files at analysis time (research skill §2), so copy first.
echo "--- [1/4] collecting inputs into this step's data/ ---"
if [[ ! -s "$SCORES" ]]; then
  echo "    missing $SCORES — run step 03 first"; exit 1
fi
cp "$SCORES" "$STEP_DIR/data/scored_mutations.csv"
WT_FASTA="$STEP_DIR/data/wildtypes.fasta"
: > "$WT_FASTA"
for dom in "${DOMAINS[@]}"; do
  # wildtypes.fasta alternates ">NAME" then the sequence.
  grep -A1 -E "^>${dom}$" "$PICK_DIR/wildtypes.fasta" | grep -v '^--$' >> "$WT_FASTA"
done
echo "    wild types: $(grep -c '^>' "$WT_FASTA") sequences -> $(basename "$WT_FASTA")"
awk '/^>/{name=$0; next}{printf "      %-8s %3d residues\n", substr(name,2), length($0)}' "$WT_FASTA"
echo

# ------------------------------------------------- 2. submit + start one esmfold run
echo "--- [2/4] folding with esmfold ---"
RUN_FILE="$STEP_DIR/data/run.txt"
if [[ -s "$RUN_FILE" ]]; then
  RUN_ID=$(cat "$RUN_FILE")
  echo "    reusing $RUN_ID (delete data/run.txt to fold again)"
else
  out=$("$PROTOPS" run submit --model esmfold --task generate \
          --sequences "$WT_FASTA" --gpu "$GPU" 2>&1)
  RUN_ID=$(grep -oP 'RUN-\d+' <<<"$out" | head -1)
  if [[ -z "$RUN_ID" ]]; then echo "FAILED to submit:"; echo "$out" | sed 's/^/        /'; exit 1; fi
  echo "    submitted $RUN_ID (queued; nothing has spent yet)"
  echo "$RUN_ID" > "$RUN_FILE"
fi

status=$("$PROTOPS" run status "$RUN_ID" 2>/dev/null | awk '/^status:/{print $2}')
if [[ "$status" != "succeeded" ]]; then
  echo "    starting a runner (a cloud VM takes 4-6 min to appear) ..."
  "$PROTOPS" runner start --run "$RUN_ID"
  "$PROTOPS" run wait "$RUN_ID"
  status=$("$PROTOPS" run status "$RUN_ID" 2>/dev/null | awk '/^status:/{print $2}')
fi
echo "    $RUN_ID: $status"
[[ "$status" == "succeeded" ]] || { echo "    run did not succeed — see: $PROTOPS run logs $RUN_ID"; exit 1; }
echo

# ------------------------------------------------- 3. download the structures
echo "--- [3/4] downloading structures ---"
"$PROTOPS" structures get --run "$RUN_ID" --out "$STEP_DIR/data/structures/"
ls -1 "$STEP_DIR/data/structures/" | sed 's/^/      /'
# The per-item metrics carry esmfold_plddt_mean / esmfold_ptm — the fold's own confidence, which
# the analysis needs: a low-pLDDT model's burial numbers cannot be trusted.
"$PROTOPS" run result "$RUN_ID" --format csv --out "$STEP_DIR/data/fold_metrics.csv" >/dev/null
echo "      fold_metrics.csv (pLDDT / pTM per sequence)"
echo

# ------------------------------------------------- 4. analyse + draw
echo "--- [4/4] per-position analysis, 2D + 3D figures, PyMOL script ---"
pipenv run python -I "$STEP_DIR/analyze.py" --step-dir "$STEP_DIR" --run-id "$RUN_ID"
echo
echo "=== done · read step.md ================================================"
