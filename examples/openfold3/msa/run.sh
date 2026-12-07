#!/usr/bin/env bash
# Fold DhaA (296 aa) with OpenFold3 twice on one GPU VM each: without an MSA (the default) and with a precomputed one (--param msa=@file).
# Needs: `protops login`, the openfold3 image on the hub. The MSA here is the first 256 rows of the DhaA alignment (a3m, first row = the query).
# Run from this folder:  PROTOPS=protops ./run.sh        (about 5 min per run once the VM is up; an L40S is ~$1.9/h, so well under $1 in total)
set -euo pipefail
PROTOPS=${PROTOPS:-protops}
SEQ=$($PROTOPS sequences import dhaa_wt.fasta | grep -o 'SEQ-[0-9]*' | head -1)
echo "== sequence $SEQ"
for MODE in no_msa msa; do
  ARGS=(--model openfold3 --task generate --sequences "$SEQ" --param seed=0 --gpu L40S)
  [ "$MODE" = msa ] && ARGS+=(--param msa=@dhaa_256.a3m)
  echo "== folding with: $MODE"
  RUN=$($PROTOPS run submit "${ARGS[@]}" --start-runner | grep -o 'RUN-[0-9]*' | head -1)
  $PROTOPS run wait "$RUN"
  $PROTOPS run result "$RUN" --format csv --out "fold_$MODE.csv"
  echo "== $MODE ($RUN): $(cut -d, -f5- "fold_$MODE.csv" | tail -1)   (openfold3_plddt_mean, openfold3_ptm)"
done
