"""esmfold: ESMFold (facebook/esmfold_v1, Hugging Face) behind the protops model contract.

Folds a sequence into a 3D structure, with no alignment search. Folding is a `generate` task whose
output is a PDB, not a new sequence: each output keeps the input's `item_id` (like `score`), so the
orchestrator stores the structure against the input sequence and creates no second sequence row
(plan, "Fold output contract"). Do not copy `esm_if`'s generate shape (`item_id=None`,
`parent_id=item`): that path would duplicate every sequence.

The one model call is `fold`; the task method only handles items, params and per-item errors, so it
is unit-tested with a fake model (tests/models/test_esmfold.py) without torch or the weights.

Params (`--param`): `num_recycles` (default: the model's own, 4), `chunk_size` (default none: set it,
e.g. 64, to trade speed for GPU memory on long sequences).

Example:
    >>> adapter = EsmfoldAdapter(); adapter.load()
    >>> out = next(adapter.generate([SequenceRecord("1", "MKTAYIAKQRQISFVKSHFSRQ")], {}))
    >>> out.structure_format, out.scores[0].metric
    ('pdb', 'esmfold_plddt_mean')
"""

import os
from collections.abc import Iterator
from dataclasses import dataclass

from protops_core import ScoreValue, SequenceRecord
from protops_model_harness import task

SOURCE = os.environ.get("ESMFOLD_DIR", "facebook/esmfold_v1")  # the image sets the folder its weights were baked into


@dataclass(frozen=True)
class Fold:
    """One folded sequence: the PDB text and the model's confidence (pLDDT on 0-100, pTM on 0-1)."""

    pdb: str
    plddt_mean: float
    ptm: float


class EsmfoldAdapter:
    """ESMFold v1: task `generate` returns a PDB per sequence, with `esmfold_plddt_mean` and `esmfold_ptm`."""

    def load(self) -> None:
        """Load the tokenizer and the folding model once, from the weights baked into the image."""
        import torch
        from transformers import AutoTokenizer, EsmForProteinFolding  # here, so tests import this module without them

        self.tokenizer = AutoTokenizer.from_pretrained(SOURCE)
        self.model = EsmForProteinFolding.from_pretrained(SOURCE).eval()
        if torch.cuda.is_available():
            self.model = self.model.cuda()
        else:  # the language model is stored in half precision, which has no LayerNorm kernel on a CPU
            self.model.esm = self.model.esm.to(torch.bfloat16)

    # --- the model call ---------------------------------------------------------------

    def fold(self, sequence: str, num_recycles: int | None, chunk_size: int | None) -> Fold:
        """Fold one sequence (one forward pass; no gradients)."""
        import torch

        self.model.trunk.set_chunk_size(chunk_size)
        tokens = self.tokenizer([sequence], return_tensors="pt", add_special_tokens=False)["input_ids"].to(self.model.device)
        with torch.no_grad():
            output = self.model(tokens, num_recycles=num_recycles)
        exists = output["atom37_atom_exists"][0, : len(sequence)].float()  # the model scores 37 atom slots per residue; mean the real atoms
        plddt = 100 * ((output["plddt"][0, : len(sequence)].float() * exists).sum() / exists.sum()).item()  # 0-1 → 0-100, like AlphaFold2
        return Fold(pdb=self.model.output_to_pdb(output)[0], plddt_mean=plddt, ptm=output["ptm"].item())

    # --- the task ---------------------------------------------------------------------

    @task("generate")
    def generate(self, items: list[SequenceRecord], params: dict) -> Iterator[SequenceRecord]:
        """One structure per input sequence, with its confidence; an item without a sequence, or one that
        does not fit in memory, comes back as an item error and the run carries on."""
        recycles, chunk = params.get("num_recycles"), params.get("chunk_size")
        for item in items:
            if not item.sequence:
                yield SequenceRecord(item_id=item.item_id, status="error", error="esmfold folds sequences; this item has none")
                continue
            try:
                folded = self.fold(item.sequence, int(recycles) if recycles is not None else None,
                                   int(chunk) if chunk is not None else None)
            except RuntimeError as error:
                if "out of memory" not in str(error).lower():
                    raise
                yield SequenceRecord(item_id=item.item_id, status="error",
                                     error=f"out of memory folding {len(item.sequence)} residues; try chunk_size=64 or a bigger GPU")
                continue
            yield SequenceRecord(item_id=item.item_id, structure=folded.pdb, structure_format="pdb", scores=[
                ScoreValue("esmfold_plddt_mean", folded.plddt_mean), ScoreValue("esmfold_ptm", folded.ptm),
            ])
