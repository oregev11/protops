"""ESM-IF (inverse folding), the first real model in protops: it does two tasks.

- **generate**: a backbone in, designed sequences out. Each structure item yields
  `num_samples` sequences sampled for its chain (`parent_id` = the item). With
  `design_positions` only those residues are redesigned; the rest keep the backbone's own
  amino acid (a region design, e.g. the positions a paper mutated to stabilise a protein).
- **score**: a (sequence, backbone) pair in, how well the sequence fits it out:
  `esm_if_ll`, the mean per-residue log-likelihood (higher = better fit), and
  `esm_if_perplexity` = exp(-ll) (lower = better).

Model: `esm_if1_gvp4_t16_142M_UR50` from fair-esm, weights baked into the image.
Inputs arrive already bleached by this model's recipe (`main.py`):
protein chains only, no waters or ligands, first alternate position, 20 amino acids.

The model calls are three small methods (`backbone`, `sample`, `log_likelihood`); the
task methods only handle items, params and per-item errors, so they're unit-tested
with a fake model (tests/models/test_esm_if.py) without torch or the weights.

Params (`--param`): `num_samples` (generate, default 1), `temperature` (generate,
default 1.0), `chain` (default: the first chain in the structure), `seed` (generate,
default none: set it for reproducible samples), `design_positions` (generate, default none =
the whole chain): the residues to redesign, as the structure's own residue numbers, e.g.
`121,186,280` or `117-121,186` (ranges are inclusive).

Example:
    >>> adapter = EsmIfAdapter(); adapter.load()
    >>> next(adapter.generate([SequenceRecord(item_id="1", structure=pdb_text)], {"num_samples": 1})).sequence
    'MKV…'
"""

import logging
import math
import tempfile
from collections.abc import Iterator

from protops_core import ScoreValue, SequenceRecord
from protops_model_harness import describe_device, pick_device, task

log = logging.getLogger("esm_if")


class ItemError(ValueError):
    """This item can't be run; the run continues (the item comes back with status="error")."""


def parse_positions(value: object) -> set[int]:
    """`121,186,200-205` (or just `121`, which `--param` reads as a number) → {121, 186, 200..205}."""
    positions: set[int] = set()
    for part in str(value if value is not None else "").replace(" ", "").split(","):
        if not part:
            continue
        low, _, high = part.partition("-")
        try:
            start, end = int(low), int(high or low)
        except ValueError:
            raise ValueError(f"design_positions: {part!r} is not a residue number or a range like 117-121") from None
        if end < start:
            raise ValueError(f"design_positions: the range {part!r} runs backwards")
        positions.update(range(start, end + 1))
    return positions


def sample_on_device(model, coords, partial_seq, temperature: float, device: str) -> str:
    """`GVPTransformerModel.sample` of fair-esm 2.0.0 with every tensor on `device`: the stock one builds them on the
    CPU, so a model on the GPU fails with a device mismatch. Same steps: encode once, then sample one token at a time."""
    import torch
    import torch.nn.functional as F
    from esm.inverse_folding.util import CoordBatchConverter

    dictionary = model.decoder.dictionary
    batch_coords, confidence, _, _, padding_mask = CoordBatchConverter(dictionary)([(coords, None, None)], device=device)
    mask_idx = dictionary.get_idx("<mask>")
    tokens = torch.full((1, 1 + len(coords)), mask_idx, dtype=torch.long, device=device)
    tokens[0, 0] = dictionary.get_idx("<cath>")
    for i, letter in enumerate(partial_seq or []):
        tokens[0, i + 1] = dictionary.get_idx(letter)
    incremental_state: dict = {}   # the decoder's cache, for speed
    with torch.no_grad():
        encoder_out = model.encoder(batch_coords, padding_mask, confidence)
        for i in range(1, len(coords) + 1):
            if tokens[0, i] != mask_idx:
                continue   # a residue the caller keeps
            logits, _ = model.decoder(tokens[:, :i], encoder_out, incremental_state=incremental_state)
            probs = F.softmax(logits[0].transpose(0, 1) / temperature, dim=-1)
            tokens[:, i] = torch.multinomial(probs, 1).squeeze(-1)
    return "".join(dictionary.get_tok(token) for token in tokens[0, 1:].tolist())


def log_likelihood_on_device(model, alphabet, coords, sequence: str, device: str) -> float:
    """`esm.inverse_folding.util.score_sequence` (the first number it returns) with tensors on `device`: the stock one ends in
    `.numpy()`, which fails on a GPU tensor. Mean log-likelihood over the sequence."""
    import numpy as np
    import torch
    import torch.nn.functional as F
    from esm.inverse_folding.util import CoordBatchConverter

    batch_coords, confidence, _, tokens, padding_mask = CoordBatchConverter(alphabet)([(coords, None, sequence)], device=device)
    target = tokens[:, 1:]
    with torch.no_grad():
        logits, _ = model.forward(batch_coords, padding_mask, confidence, tokens[:, :-1])
        loss = F.cross_entropy(logits, target, reduction="none")[0].cpu().numpy()
    real = ~(target == alphabet.padding_idx)[0].cpu().numpy()
    return float(-np.sum(loss * real) / np.sum(real))


class EsmIfAdapter:
    device = "cpu"   # load() sets it; a test that skips load() stays on the CPU

    def load(self) -> None:
        import esm  # heavy (torch); only in the model image

        self.device = pick_device()
        self.model, self.alphabet = esm.pretrained.esm_if1_gvp4_t16_142M_UR50()
        self.model = self.model.eval().to(self.device)
        log.info("esm_if loaded on %s", describe_device())

    # --- the model calls -------------------------------------------------------------

    def chain_structure(self, pdb_text: str, chain: str | None):
        """The chain's atoms (the first chain when none is named)."""
        from biotite.structure import get_chains
        from esm.inverse_folding.util import load_structure

        with tempfile.NamedTemporaryFile("w", suffix=".pdb") as handle:
            handle.write(pdb_text)
            handle.flush()
            structure = load_structure(handle.name)  # every chain's backbone, parsed once
        chains = list(get_chains(structure))
        if chain is not None and chain not in chains:
            raise ItemError(f"chain {chain} not in the structure (it has {', '.join(chains)})")
        return structure[structure.chain_id == (chain or chains[0])]

    def backbone(self, pdb_text: str, chain: str | None) -> tuple[object, str]:
        """The chain's backbone coordinates (L × 3 atoms × 3) and its native sequence."""
        from esm.inverse_folding.util import extract_coords_from_structure

        return extract_coords_from_structure(self.chain_structure(pdb_text, chain))

    def residue_numbers(self, pdb_text: str, chain: str | None) -> list[int]:
        """The structure's own residue number of each backbone residue, in backbone order."""
        from biotite.structure import get_residues

        return [int(number) for number in get_residues(self.chain_structure(pdb_text, chain))[0]]

    def sample(self, coords: object, temperature: float, partial_seq: list[str] | None = None) -> str:
        if self.device != "cpu":
            return sample_on_device(self.model, coords, partial_seq, temperature, self.device)
        return self.model.sample(coords, partial_seq=partial_seq, temperature=temperature)

    def log_likelihood(self, coords: object, sequence: str) -> float:
        if self.device != "cpu":
            return log_likelihood_on_device(self.model, self.alphabet, coords, sequence, self.device)
        from esm.inverse_folding.util import score_sequence

        ll, _ = score_sequence(self.model, self.alphabet, coords, sequence)
        return float(ll)

    def seed(self, seed: int) -> None:
        import torch

        torch.manual_seed(seed)

    # --- the tasks --------------------------------------------------------------------

    @task("generate")
    def generate(self, items: list[SequenceRecord], params: dict) -> Iterator[SequenceRecord]:
        n = int(params.get("num_samples", 1))
        temperature = float(params.get("temperature", 1.0))
        design = parse_positions(params.get("design_positions"))
        if params.get("seed") is not None:
            self.seed(int(params["seed"]))
        for item in items:
            try:
                coords, native = self._backbone(item, params)
                partial = self._partial_seq(item, params, native, design)
            except ItemError as exc:
                yield SequenceRecord(item_id=None, parent_id=item.item_id, status="error", error=str(exc))
                continue
            for _ in range(n):
                yield SequenceRecord(item_id=None, parent_id=item.item_id, sequence=self.sample(coords, temperature, partial))

    @task("score")
    def score(self, items: list[SequenceRecord], params: dict) -> Iterator[SequenceRecord]:
        for item in items:
            try:
                if not item.sequence:
                    raise ItemError("score needs a sequence and a structure; this item has no sequence")
                coords, native = self._backbone(item, params)
                if len(item.sequence) != len(native):
                    raise ItemError(f"the sequence has {len(item.sequence)} residues, "
                                    f"the backbone {len(native)}: they must match")
                ll = self.log_likelihood(coords, item.sequence)
            except ItemError as exc:
                yield SequenceRecord(item_id=item.item_id, status="error", error=str(exc))
                continue
            yield SequenceRecord(item_id=item.item_id, scores=[ScoreValue("esm_if_ll", ll),
                                                               ScoreValue("esm_if_perplexity", math.exp(-ll))])

    def _partial_seq(self, item: SequenceRecord, params: dict, native: str, design: set[int]) -> list[str] | None:
        """The native sequence with `<mask>` at the positions to design; None designs the whole chain."""
        if not design:
            return None
        numbers = self.residue_numbers(item.structure, params.get("chain"))
        if len(numbers) != len(native) or len(set(numbers)) != len(numbers):
            raise ItemError("design_positions needs one unique residue number per backbone residue; "
                            "this chain has insertion codes or gaps it cannot map")
        if missing := sorted(design - set(numbers)):
            raise ItemError(f"design_positions {missing} are not residues of the chain "
                            f"(it runs {numbers[0]}..{numbers[-1]})")
        return ["<mask>" if number in design else aa for number, aa in zip(numbers, native)]

    def _backbone(self, item: SequenceRecord, params: dict) -> tuple[object, str]:
        if not item.structure:
            raise ItemError("ESM-IF needs a structure (a backbone); this item has none")
        return self.backbone(item.structure, params.get("chain"))
