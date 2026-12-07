#!/usr/bin/env bash
# Run the Proteina modes end to end on the cloud hub's GPU and check what comes back.
#
#   examples/proteina/test_modes.sh                  # all cases, one after the other (a T4 VM each: ~10 min and ~$0.05 per case)
#   examples/proteina/test_modes.sh fold_alpha       # one case: unconditional | fold_alpha | fold_beta | fold_alpha_beta | motif | autoguidance | long_chain
#
# Needs: `protops login` to the hub, the image shipped (`protops build proteina && protops images push proteina`), aws CLI.
# For each case: submit a run -> wait -> find the STR-n it made in the bucket -> download the PDBs -> check_backbones.py prints the numbers.
# Output: data/proteina/<case>/*.pdb, <case>/check.txt, and data/proteina/summary.txt.
set -euo pipefail
cd "$(dirname "$0")/../.."
export PATH="$PWD/bin:$PATH"

UBQ=examples/alphafold2/1ubq.pdb                       # ubiquitin: the motif source (its helix A23-34)
OUT=data/proteina
N=${N:-4}                                              # designs per case
CASES=("$@"); [[ $# -gt 0 ]] || CASES=(unconditional fold_alpha fold_beta fold_alpha_beta motif autoguidance long_chain)

declare -A INPUT PARAMS COUNT
COUNT[long_chain]=2                                    # 400-residue chains are slow and big: fewer
G100=$(printf 'G%.0s' $(seq 1 100))                    # only the LENGTH (100) of a sequence item is used
for c in unconditional fold_alpha fold_beta fold_alpha_beta autoguidance; do INPUT[$c]="--sequences seq:$G100"; done
PARAMS[unconditional]="--param mode=unconditional"
PARAMS[fold_alpha]="--param mode=fold_class --param cath_code=1.x.x.x"          # mainly alpha
PARAMS[fold_beta]="--param mode=fold_class --param cath_code=2.x.x.x"           # mainly beta
PARAMS[fold_alpha_beta]="--param mode=fold_class --param cath_code=3.x.x.x"     # alpha beta
PARAMS[autoguidance]="--param mode=autoguidance"                          # v1.4 steered away from its early self, ODE, guidance_weight 2
L400=$(printf 'G%.0s' $(seq 1 400))
INPUT[long_chain]="--sequences seq:$L400"              # long chains: 300-800 residues
PARAMS[long_chain]="--param mode=long_chain"
INPUT[motif]="--structures $UBQ"
PARAMS[motif]="--param mode=motif_scaffolding --param contigs=15-25/A23-34/15-25 --param motif_min_length=50 --param motif_max_length=70"

ids() { aws s3 ls "$BUCKET/structures/" | grep -o 'STR-[0-9]*' | sed 's/STR-//' | sort -n; }
BUCKET=$(protops whoami | awk '/^storage:/ {print $2}')
echo "== hub: $(protops whoami | awk '/^API:/ {print $2}')   bucket: $BUCKET"
mkdir -p "$OUT"

for CASE in "${CASES[@]}"; do
  NN=${COUNT[$CASE]:-$N}
  echo; echo "== [$CASE] submitting $NN designs"
  START=$(date +%s); BEFORE=$(ids | tail -n 1)
  # shellcheck disable=SC2086
  RUN=$(protops run submit --model proteina --task generate ${INPUT[$CASE]} ${PARAMS[$CASE]} --param num_samples=$NN --param seed=0 \
        --gpu T4 --start-runner | grep -o 'RUN-[0-9]*' | head -n 1)
  echo "== [$CASE] $RUN: waiting (4-6 min for the VM, then the sampling)"
  STATUS=$(protops run wait "$RUN" | tail -n 1) || true
  echo "== [$CASE] $RUN: $STATUS ($(( $(date +%s) - START ))s)"
  mkdir -p "$OUT/$CASE"; rm -f "$OUT/$CASE"/*.pdb
  # the outputs are the structures made after the submit; the motif case also made its input handle, so take the newest N
  for S in $(ids | awk -v b="$BEFORE" '$1 > b' | tail -n "$NN"); do aws s3 cp --only-show-errors "$BUCKET/structures/STR-$S.pdb" "$OUT/$CASE/STR-$S.pdb"; done
  pipenv run python -I examples/proteina/check_backbones.py "$OUT/$CASE"/STR-*.pdb | tee "$OUT/$CASE/check.txt"
  echo "$CASE $RUN $STATUS" >> "$OUT/summary.txt"
done
echo; echo "== done: $OUT/summary.txt"
