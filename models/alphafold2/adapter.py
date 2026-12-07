"""alphafold2: AlphaFold2 (via ColabFold 1.6.1, `alphafold2_ptm` weights) behind the protops model contract.

Folds a sequence into a 3D structure. Like esmfold, folding is a `generate` task whose output is a PDB
for the input sequence: each output keeps the input's `item_id`, carries `structure` and the confidence
scores, and has no `parent_id` and no `sequence`, so the orchestrator stores the structure against the input
sequence and creates no second sequence row (plan, "Fold output contract").

Single-sequence mode only: no alignment search, so no network and no sequence databases. That is the mode
Sumida et al. (JACS 2024) used to filter the myoglobin designs; their TEV filter used an alignment
template, which protops cannot pass yet (a documented deviation). Predictions are
usually less accurate without an alignment, so compare designs with the native sequence folded the same way.

The one model call is `predict`, which runs the `colabfold_batch` command on a chunk of sequences (the
model compiles once per chunk, not per sequence). The task method only handles items, params and
per-item errors, so it is unit-tested with a fake model (tests/models/test_alphafold2.py) without JAX or weights.

Params (`--param`): `model` (1-5, which of AlphaFold2's five networks; default 1; Sumida used 4 for
myoglobin and 3 for TEV), `num_recycles` (default 3; Sumida used 10 and 6), `seed` (default 0).

Example:
    >>> adapter = Alphafold2Adapter(); adapter.load()
    >>> out = next(adapter.generate([SequenceRecord("1", "MKTAYIAKQRQISFVKSHFSRQ")], {"model": 4, "num_recycles": 10}))
    >>> out.structure_format, [s.metric for s in out.scores]
    ('pdb', ['alphafold2_plddt_mean', 'alphafold2_ptm'])
"""

import glob
import json
import os
import subprocess
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass

from protops_core import ScoreValue, SequenceRecord
from protops_model_harness import task

DATA_DIR = os.environ.get("COLABFOLD_DATA", "/opt/colabfold")  # the AlphaFold2 parameters, baked into the image
CHUNK = 16  # sequences per colabfold_batch call


@dataclass(frozen=True)
class Fold:
    """One folded sequence: the PDB text and the model's confidence (pLDDT on 0-100, pTM on 0-1)."""

    pdb: str
    plddt_mean: float
    ptm: float


class Alphafold2Adapter:
    """AlphaFold2 (ColabFold, single sequence): task `generate` returns a PDB per sequence, with
    `alphafold2_plddt_mean` and `alphafold2_ptm`."""

    def load(self) -> None:
        """Check the parameters are in the image. ColabFold loads and compiles the network per call, so there is nothing to keep."""
        if not os.path.isdir(f"{DATA_DIR}/params"):
            raise RuntimeError(f"no AlphaFold2 parameters in {DATA_DIR}/params (they are baked into the image at build time)")

    # --- the model call ---------------------------------------------------------------

    def predict(self, sequences: list[str], model: int, num_recycles: int, seed: int) -> list[Fold | None]:
        """Fold `sequences` in one `colabfold_batch` call; None for a sequence it produced nothing for."""
        with tempfile.TemporaryDirectory() as folder:
            with open(f"{folder}/in.fasta", "w") as handle:
                handle.writelines(f">s{i}\n{sequence}\n" for i, sequence in enumerate(sequences))
            try:
                subprocess.run(
                    ["colabfold_batch", f"{folder}/in.fasta", f"{folder}/out", "--msa-mode", "single_sequence",
                     "--model-type", "alphafold2_ptm", "--num-models", "1", "--model-order", str(model),
                     "--num-recycle", str(num_recycles), "--random-seed", str(seed), "--rank", "plddt",
                     "--data", DATA_DIR, "--overwrite-existing-results"],
                    check=True, capture_output=True, text=True)
            except subprocess.CalledProcessError as exc:   # keep the reason (out of memory, bad sequence): it is in stderr
                raise RuntimeError(f"colabfold_batch failed (exit {exc.returncode}): {exc.stderr[-1500:].strip()}") from exc
            return [self.read(folder, f"s{i}") for i in range(len(sequences))]

    @staticmethod
    def read(folder: str, name: str) -> Fold | None:
        """The top-ranked prediction of `name` from colabfold's output folder."""
        pdbs = glob.glob(f"{folder}/out/{name}_unrelaxed_rank_001_*.pdb")
        scores = glob.glob(f"{folder}/out/{name}_scores_rank_001_*.json")
        if not pdbs or not scores:
            return None
        with open(scores[0]) as handle:
            data = json.load(handle)
        with open(pdbs[0]) as handle:
            return Fold(handle.read(), sum(data["plddt"]) / len(data["plddt"]), float(data["ptm"]))

    # --- the task ---------------------------------------------------------------------

    @task("generate")
    def generate(self, items: list[SequenceRecord], params: dict) -> Iterator[SequenceRecord]:
        """One structure per input sequence, with its confidence; an item without a sequence, or one
        ColabFold produced nothing for, comes back as an item error and the run carries on."""
        model, recycles, seed = int(params.get("model", 1)), int(params.get("num_recycles", 3)), int(params.get("seed", 0))
        if model not in range(1, 6):
            raise ValueError(f"model={model}: AlphaFold2 has networks 1-5")
        todo = [i for i, item in enumerate(items) if item.sequence]  # positions in `items`
        folded: dict[int, Fold | None] = {}
        for start in range(0, len(todo), CHUNK):
            chunk = todo[start:start + CHUNK]
            folded.update(zip(chunk, self.predict([items[i].sequence for i in chunk], model, recycles, seed)))
        for i, item in enumerate(items):
            if not item.sequence:
                yield SequenceRecord(item_id=item.item_id, status="error", error="alphafold2 folds sequences; this item has none")
            elif folded[i] is None:
                yield SequenceRecord(item_id=item.item_id, status="error", error="colabfold produced no structure for this sequence")
            else:
                fold = folded[i]
                yield SequenceRecord(item_id=item.item_id, structure=fold.pdb, structure_format="pdb", scores=[
                    ScoreValue("alphafold2_plddt_mean", fold.plddt_mean), ScoreValue("alphafold2_ptm", fold.ptm),
                ])
