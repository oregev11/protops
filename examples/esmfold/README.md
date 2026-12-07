# Example: fold ubiquitin with ESMFold, by hand

*Created 2026-11-03.* Give **ESMFold** a protein *sequence* and it predicts the 3D structure in one pass, with no
alignment search. You fold **ubiquitin** (76 residues), download the structure as a PDB, and check it against the real crystal
structure (1UBQ, shipped in `examples/alphafold2/`). Three commands plus a check; CPU only, $0; about 15 minutes of waiting for
the fold, plus a one-off ~11 GB image build (8.4 GB of weights). For a notebook with plots and a comparison of recycles, see the
[AlphaFold2 example](../alphafold2/README.md): same steps, same file formats.

```
  ubiquitin sequence ──► protops run submit (esmfold, generate) ──► STR-n  +  esmfold_plddt_mean, esmfold_ptm
                                                                      │
                          protops structures export STR-n ──► data/esmfold/fold.pdb ──► rmsd_to_crystal.py ──► "0.79 A"
```

## 0 · Start protops (once)

From the repo root, with Docker running and `bin/` on your `PATH` ([setup, section 0](../../docs/setup.md)):

```bash
protops up && protops login --url http://localhost:8000    # Postgres + API + web UI on this machine, and connect this terminal to it
protops build runner && protops build esmfold              # the two images (first time: the model image is ~11 GB, allow ≈ 20 min)
protops whoami                                             # check: it should say http://localhost:8000
```

`protops whoami` must show your **local** API: a terminal logged in to a cloud hub would rent that hub's machines.

## 1 · Fold the sequence

```bash
UBQ=MQIFVKTLTGKTITLEVEPSDTIENVKAKIQDKEGIPPDQQRLIFAGKQLEDGRTLSDYNIQKESTLHLVLRLRGG
protops run submit --model esmfold --task generate --sequences seq:$UBQ --start-runner     # -> RUN-1
protops run wait RUN-1                                                                       # ≈ 8 min to load + 14 min to fold on 4 CPU cores
```

A fold is a `generate` task: the output is a structure stored against your sequence (no new sequence). Parameters
(`--param num_recycles=4`, `--param chunk_size=64`) are in [models/esmfold/README.md](../../models/esmfold/README.md).
Watch the run at <http://localhost:8000/#/tables/public/runs>.

## 2 · Download the scores and the structure

```bash
mkdir -p data/esmfold
protops run result RUN-1 --format csv --out data/esmfold/fold.csv        # esmfold_plddt_mean (0-100) and esmfold_ptm (0-1)
protops structures export $(tail -n 1 data/esmfold/fold.csv | cut -d, -f4) --out data/esmfold/fold.pdb   # the STR-n handle is column 4
```

`esmfold_plddt_mean` is ESMFold's confidence (above 90 very high, below 50 do not trust); `esmfold_ptm` is its confidence in the
whole fold. The PDB's B-factor column is ESMFold's own 0-1 scale, not 0-100: read the scores, not the B-factors.

## 3 · Check it against the crystal

```bash
pipenv run python examples/esmfold/rmsd_to_crystal.py data/esmfold/fold.pdb
```

**What you should see:** a line like `76 C-alpha atoms, RMSD to examples/alphafold2/1ubq.pdb: 0.79 A`. Below 1 Å is nearly the same
structure; above 5 Å is a different fold. The wrapper's own check on the real model gave **0.79 Å** (mean confidence 90); a short,
hard protein (crambin, 46 residues) gave pLDDT 48.6 and 7.9 Å, and the low score said so: read pLDDT before trusting a fold.

## On the cloud hub (GPU)

The same example on a GPU the hub rents for the run: **45 s of folding instead of ≈ 22 min** (plus 4-6 min to start the VM,
≈ $0.05). Log in to the hub instead of step 0, ship the image once, and add `--gpu T4`:

```bash
protops login                                              # the hub's URL + key (`protops whoami` must show the hub, not localhost)
protops build esmfold && protops images push esmfold       # once: the image goes to the hub's registry (17.9 GB on disk)
UBQ=MQIFVKTLTGKTITLEVEPSDTIENVKAKIQDKEGIPPDQQRLIFAGKQLEDGRTLSDYNIQKESTLHLVLRLRGG
protops run submit --model esmfold --task generate --sequences seq:$UBQ --gpu T4 --start-runner   # -> RUN-n
protops run wait RUN-n && protops run result RUN-n --format csv      # a row with a STR-n and the two scores: if it is empty, the fold failed
```

`run wait` printing `succeeded — 1 produced` is not proof: a model that failed on every item reads the same, and the only trace is in
`protops run logs RUN-n`. The CSV row is the proof.

`protops structures export STR-n` needs a hub whose API is new enough (`/api/v1/structures/STR-n/file`); an older one answers "the API
has no /api/v1/structures/…/file". Until it is updated, read the file from the hub's bucket (`protops whoami` prints it as `storage:`):

```bash
aws s3 cp s3://<the bucket>/structures/STR-n.pdb data/esmfold/fold.pdb && pipenv run python examples/esmfold/rmsd_to_crystal.py data/esmfold/fold.pdb
```

**What the hub gave (2026-11-04, T4):** RUN-58, 45 s, **pLDDT 85.8, pTM 0.83, 0.81 Å** to the crystal (the CPU check: 90, 0.79 Å).

## Test

```bash
PYTHONPATH=src pipenv run pytest -q tests/examples/test_esmfold_example.py     # the RMSD script on rotated and shaken copies of the crystal; no Docker
```

**Verified on the hub (2026-11-04):** "On the cloud hub" above (RUN-58, T4), the CSV's column 4 being the `STR-n`, the S3 download and
the RMSD script on the real fold, and the `structures export` error against an older hub. **Unverified by me:** the CPU path through a
local `protops up` (the 0.79 Å number is from the 2026-10-25 run of the wrapper), and `structures export` against a current hub.
