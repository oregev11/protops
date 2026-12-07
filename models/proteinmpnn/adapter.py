"""proteinmpnn: ProteinMPNN (Dauparas et al. 2022) behind the protops model contract.

Inverse folding: a backbone in, sequences that should fold into it out. Two tasks:

- **generate**: a backbone in, designed sequences out. Each structure item yields `num_samples`
  sequences for its chain (`parent_id` = the item), each with `proteinmpnn_ll`, the mean
  log-likelihood of the *redesigned* residues under the model (higher = a better fit).
- **score**: a (sequence, backbone) pair in, how well the sequence fits it out: `proteinmpnn_ll`
  (mean per residue) and `proteinmpnn_ll_total` (the sum; use this to compare mutants of one protein).

The recipe of Sumida et al. (JACS 2024) is three params: `fixed_positions` keeps residues as
in the backbone (the ones near the ligand), `omit_aas` bans amino acids (`C`), `temperature` 0.1-0.3,
with the model trained on 0.2 A of backbone noise (`noise=20`, the default).

The model code is the upstream repo (pinned in the Dockerfile) used in-process. Its calls are three
small methods (`features`, `design`, `score_sequence`); the task methods only handle items, params and
per-item errors, so they are unit-tested with a fake model (tests/models/test_proteinmpnn.py) without
torch or the weights. `chain_numbering` maps PDB residue numbers to upstream's positions and needs neither.

Params (`--param`): `num_samples` (generate, default 1), `temperature` (generate, default 0.1), `seed`
(default none: set it for reproducible samples), `chain` (default: the first chain in the structure; `A,B` designs several chains together,
each design then comes back as one sequence joined with `/` in chain-letter order, `ll` over all designed residues),
`fixed_positions` (generate; the structure's own residue numbers, e.g. `121,186` or `117-121,186`; `A:1-10,B:5` names the
chain of each part, and a bare number belongs to the first designed chain; `52` fixes every residue numbered 52, insertion
codes included, `52A` only that one),
`omit_aas` (generate; e.g. `C` or `CM`), `noise` (2, 10, 20 or 30: the backbone noise the weights were
trained with, in hundredths of an angstrom; default 20), `weights` (`vanilla` or `soluble`, default vanilla).

Example:
    >>> adapter = ProteinmpnnAdapter(); adapter.load()
    >>> params = {"num_samples": 2, "fixed_positions": "10-20", "omit_aas": "C"}
    >>> [d.sequence for d in adapter.generate([SequenceRecord(item_id="1", structure=pdb_text)], params)]
    ['MKV…', 'MKI…']
"""

import logging
import os
import re
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass

from protops_core import ScoreValue, SequenceRecord
from protops_model_harness import describe_device, pick_device, task

log = logging.getLogger("proteinmpnn")

HOME = os.environ.get("PROTEINMPNN_DIR", "/opt/ProteinMPNN")
ALPHABET = "ACDEFGHIKLMNPQRSTVWYX"  # upstream's order; X = unknown
BATCH = 8  # designs sampled per forward pass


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
            raise ValueError(f"fixed_positions: {part!r} is not a residue number or a range like 117-121") from None
        if end < start:
            raise ValueError(f"fixed_positions: the range {part!r} runs backwards")
        positions.update(range(start, end + 1))
    return positions


def parse_fixed(value: object) -> dict[str | None, set[int | tuple[int, str]]]:
    """`A:1-10,B:5,52A` → {"A": {1..10}, "B": {5}, None: {(52, "A")}}. The key is the chain a part names (None: the first designed
    chain); a plain number is every residue with that number, `52A` is one insertion-coded residue.

    >>> parse_fixed("A:1-3,7")
    {'A': {1, 2, 3}, None: {7}}
    """
    found: dict[str | None, set[int | tuple[int, str]]] = {}
    for part in str(value if value is not None else "").replace(" ", "").split(","):
        if not part:
            continue
        chain, colon, body = part.rpartition(":")
        if colon and not chain:
            raise ValueError(f"fixed_positions: {part!r} has no chain before the colon")
        coded = re.fullmatch(r"(\d+)([A-Za-z])", body)
        found.setdefault(chain or None, set()).update({(int(coded[1]), coded[2])} if coded else parse_positions(body))
    return found


def fixed_indices(residues: list[tuple[int, str] | None], keys: set[int | tuple[int, str]]) -> set[int]:
    """The 1-based positions (upstream's) of the residues that `keys` name."""
    return {i + 1 for i, residue in enumerate(residues) if residue and (residue[0] in keys or residue in keys)}


def parse_omit(value: object) -> str:
    """`CM` → "CM" (letters of the 20 amino acids only); X is always omitted by the model itself."""
    letters = str(value if value is not None else "").replace(",", "").replace(" ", "").upper()
    unknown = sorted(set(letters) - set(ALPHABET[:-1]))
    if unknown:
        raise ValueError(f"omit_aas: {''.join(unknown)!r} is not an amino acid letter")
    return letters


def chain_ids(pdb_text: str) -> list[str]:
    """The chains with atoms, in file order."""
    seen: list[str] = []
    for line in pdb_text.splitlines():
        if (line.startswith("ATOM") or line.startswith("HETATM") and line[17:20] == "MSE") and line[21] not in seen:
            seen.append(line[21])
    return seen


def chain_residues(pdb_text: str, chain: str) -> list[tuple[int, str] | None]:
    """(number, insertion code) at each position of upstream's sequence for `chain`, None where the structure has no
    residue. Upstream runs from the first to the last residue number and leaves a gap position for every missing
    number, so this does the same (an insertion code takes a position of its own, in file order)."""
    present: dict[int, list[str]] = {}
    for line in pdb_text.splitlines():
        if (line.startswith("ATOM") or line.startswith("HETATM") and line[17:20] == "MSE") and line[21] == chain:
            number = line[22:27].strip()
            code = number[-1] if number[-1].isalpha() else ""
            codes = present.setdefault(int(number[:-1] if code else number), [])
            if code not in codes:
                codes.append(code)
    if not present:
        raise ItemError(f"chain {chain!r} has no atoms")
    residues: list[tuple[int, str] | None] = []
    for number in range(min(present), max(present) + 1):
        residues.extend([(number, code) for code in present[number]] if number in present else [None])
    return residues


def chain_numbering(pdb_text: str, chain: str) -> list[int | None]:
    """The PDB residue number at each position of upstream's sequence for `chain` (None at a gap): `chain_residues` without the codes."""
    return [residue[0] if residue else None for residue in chain_residues(pdb_text, chain)]


@dataclass(frozen=True)
class Design:
    """One designed chain: its sequence over upstream's positions (X where the structure has a gap)
    and the mean log-likelihood of the redesigned residues."""

    sequence: str
    ll: float


class ProteinmpnnAdapter:
    """ProteinMPNN: tasks `generate` (designed sequences) and `score` (`proteinmpnn_ll`, `proteinmpnn_ll_total`)."""

    device = "cpu"   # load() sets it; a test that skips load() stays on the CPU

    def load(self) -> None:
        """Load the default weights (vanilla, 0.2 A noise) once; the other 7 checkpoints load when first asked for."""
        import sys

        sys.path.insert(0, HOME)  # upstream is a script repo, not a package
        self.device = pick_device()
        self.models: dict[tuple[str, int], object] = {}
        self.model("vanilla", 20)
        log.info("proteinmpnn loaded on %s", describe_device())

    def model(self, weights: str, noise: int):
        """The checkpoint trained with `noise`/100 A of backbone noise (cached); upstream's `v_48_<noise>` files."""
        import torch
        from protein_mpnn_utils import ProteinMPNN

        if (weights, noise) not in self.models:
            folder = {"vanilla": "vanilla_model_weights", "soluble": "soluble_model_weights"}.get(weights)
            path = f"{HOME}/{folder}/v_48_{noise:03d}.pt"
            if folder is None or not os.path.isfile(path):
                raise ValueError(f"weights={weights!r} noise={noise}: use vanilla|soluble and noise 2, 10, 20 or 30")
            checkpoint = torch.load(path, map_location="cpu")
            model = ProteinMPNN(ca_only=False, num_letters=21, node_features=128, edge_features=128, hidden_dim=128,
                                num_encoder_layers=3, num_decoder_layers=3, augment_eps=0.0,
                                k_neighbors=checkpoint["num_edges"])
            model.load_state_dict(checkpoint["model_state_dict"])
            self.models[(weights, noise)] = model.eval().to(self.device)
        return self.models[(weights, noise)]

    # --- the model calls -------------------------------------------------------------

    def features(self, pdb_text: str, chains: list[str], fixed: dict[str, set[int]], copies: int):
        """Upstream's tensors for `copies` of this backbone: `chains` redesignable except at the 1-based positions in
        `fixed[chain]`, every other chain visible context. Upstream sorts the designed chains by letter."""
        import copy

        from protein_mpnn_utils import parse_PDB, tied_featurize

        with tempfile.TemporaryDirectory() as folder:
            path = f"{folder}/backbone.pdb"
            with open(path, "w") as handle:
                handle.write(pdb_text)
            parsed = parse_PDB(path)[0]
        letters = [key[-1] for key in parsed if key.startswith("seq_chain")]
        for chain in chains:
            if chain not in letters:
                raise ItemError(f"chain {chain!r} is not in the structure (chains: {', '.join(letters)})")
        name = parsed["name"]
        designed = {name: (list(chains), [c for c in letters if c not in chains])}
        fixed_positions = {name: {c: sorted(fixed.get(c, ())) for c in letters}}
        return tied_featurize([copy.deepcopy(parsed) for _ in range(copies)], self.device, designed, fixed_positions)

    def design(self, pdb_text: str, chains: list[str], fixed: dict[str, set[int]], num: int, temperature: float,
               omit: str, weights: str, noise: int) -> list[Design]:
        """`num` sampled sequences for `chains` together, in batches: each `Design.sequence` is the designed chains one after
        the other in chain-letter order, `ll` over all their redesigned residues."""
        import numpy as np
        import torch
        from protein_mpnn_utils import _S_to_seq, _scores

        model = self.model(weights, noise)
        omit_np = np.array([letter in omit + "X" for letter in ALPHABET], dtype=np.float32)
        designs: list[Design] = []
        with torch.no_grad():
            for _ in range(0, num, BATCH):
                copies = min(BATCH, num - len(designs))
                (X, S, mask, _l, chain_M, chain_enc, _cl, _vl, _ml, _mcl, chain_M_pos, omit_AA_mask, residue_idx, _dm,
                 _tp, pssm_coef, pssm_bias, pssm_log_odds, bias_by_res, _tb) = self.features(pdb_text, chains, fixed, copies)
                randn = torch.randn(chain_M.shape, device=X.device)
                sampled = model.sample(X, randn, S, chain_M, chain_enc, residue_idx, mask=mask, temperature=temperature,
                                       omit_AAs_np=omit_np, bias_AAs_np=np.zeros(len(ALPHABET)), chain_M_pos=chain_M_pos,
                                       omit_AA_mask=omit_AA_mask, pssm_coef=pssm_coef, pssm_bias=pssm_bias, pssm_multi=0.0,
                                       pssm_log_odds_flag=False, pssm_log_odds_mask=(pssm_log_odds > 0.0).float(),
                                       pssm_bias_flag=False, bias_by_res=bias_by_res)
                log_probs = model(X, sampled["S"], mask, chain_M * chain_M_pos, residue_idx, chain_enc, randn,
                                  use_input_decoding_order=True, decoding_order=sampled["decoding_order"])
                nll = _scores(sampled["S"], log_probs, mask * chain_M * chain_M_pos)
                designs += [Design(_S_to_seq(sampled["S"][i], chain_M[i]), -nll[i].item()) for i in range(copies)]
        return designs

    def score_sequence(self, pdb_text: str, chain: str, sequence: str, weights: str, noise: int) -> tuple[float, float]:
        """(mean, total) log-likelihood of `sequence` on the backbone's `chain` (upstream's positions, X at gaps)."""
        import torch
        from protein_mpnn_utils import _scores

        model = self.model(weights, noise)
        (X, S, mask, _l, chain_M, chain_enc, _cl, _vl, _ml, _mcl, _pos, _omit, residue_idx, *_rest) = \
            self.features(pdb_text, [chain], {}, 1)
        designed = chain_M[0].bool()   # True on the residues of the chain being scored, wherever upstream put them
        if int(designed.sum()) != len(sequence):
            raise ItemError(f"the sequence has {len(sequence)} positions but chain {chain} has {int(designed.sum())}")
        S[0, designed] = torch.tensor([ALPHABET.index(letter) for letter in sequence], device=S.device)
        with torch.no_grad():
            log_probs = model(X, S, mask, chain_M, residue_idx, chain_enc, torch.randn(chain_M.shape, device=X.device))
            used = mask * chain_M
            mean = -_scores(S, log_probs, used)[0].item()
        return mean, mean * used.sum().item()

    # --- the tasks -------------------------------------------------------------------

    def settings(self, params: dict) -> tuple[str, str, int]:
        """(weights, chain letter or "", noise) from params, with their defaults."""
        return str(params.get("weights", "vanilla")), str(params.get("chain") or ""), int(params.get("noise", 20))

    def resolve(self, item: SequenceRecord, chain: str) -> tuple[str, list[int | None]]:
        """The one chain to score (the first when none is named) and its residue numbering."""
        if not item.structure:
            raise ItemError("proteinmpnn needs a backbone; this item has no structure")
        if "," in chain:
            raise ItemError("score takes one chain at a time (chain=A)")
        chain = chain or chain_ids(item.structure)[0]
        return chain, chain_numbering(item.structure, chain)

    def resolve_chains(self, item: SequenceRecord, chains: list[str]) -> tuple[list[str], dict[str, list[tuple[int, str] | None]]]:
        """The chains to design (the first in the file when none is named), sorted by letter as upstream does, and their residues."""
        if not item.structure:
            raise ItemError("proteinmpnn needs a backbone; this item has no structure")
        letters = sorted(chains or chain_ids(item.structure)[:1])
        return letters, {letter: chain_residues(item.structure, letter) for letter in letters}

    @task("generate")
    def generate(self, items: list[SequenceRecord], params: dict) -> Iterator[SequenceRecord]:
        """`num_samples` sequences per backbone item (several designed chains: one sequence joined with `/`); an item that
        can't be run is an item error."""
        weights, chain, noise = self.settings(params)
        chains = [letter for letter in chain.replace(" ", "").split(",") if letter]
        num, temperature = int(params.get("num_samples", 1)), float(params.get("temperature", 0.1))
        wanted, omit = parse_fixed(params.get("fixed_positions")), parse_omit(params.get("omit_aas"))
        self.apply_seed(params)
        for item in items:
            try:
                letters, residues = self.resolve_chains(item, chains)
                keys: dict[str, set] = {}
                for named, positions in wanted.items():   # a part with no chain belongs to the first designed chain
                    keys.setdefault(named or (chains or letters)[0], set()).update(positions)
                if stray := sorted(set(keys) - set(letters)):
                    raise ItemError(f"fixed_positions: chain {stray[0]} is not being designed (chain={','.join(letters)})")
                keep = {letter: fixed_indices(residues[letter], keys.get(letter, set())) for letter in letters}
                for letter in letters:
                    if keys.get(letter) and not keep[letter]:
                        raise ItemError(f"fixed_positions: none of the residue numbers is in chain {letter}")
                designs = self.design(item.structure, letters, keep, num, temperature, omit, weights, noise)
            except ItemError as error:
                yield SequenceRecord(item_id=item.item_id, status="error", error=str(error))
                continue
            for design in designs:
                yield SequenceRecord(item_id=None, sequence=self.join_chains(design.sequence, letters, residues),
                                     parent_id=item.item_id, scores=[ScoreValue("proteinmpnn_ll", design.ll)])

    @staticmethod
    def join_chains(sequence: str, letters: list[str], residues: dict[str, list]) -> str:
        """Upstream's designed positions (the chains one after the other, X at gaps) → the chains' residues joined with `/`."""
        parts, start = [], 0
        for letter in letters:
            piece = sequence[start:start + len(residues[letter])]
            parts.append("".join(a for a, residue in zip(piece, residues[letter], strict=True) if residue))
            start += len(residues[letter])
        if start != len(sequence):
            raise ItemError(f"the model returned {len(sequence)} positions for chains {','.join(letters)}, expected {start}")
        return "/".join(parts)

    @task("score")
    def score(self, items: list[SequenceRecord], params: dict) -> Iterator[SequenceRecord]:
        """How well each item's sequence fits its backbone; an item missing either, or whose sequence
        does not match the chain's residues, is an item error."""
        weights, chain, noise = self.settings(params)
        self.apply_seed(params)
        for item in items:
            try:
                letter, numbering = self.resolve(item, chain)
                if not item.sequence:
                    raise ItemError("proteinmpnn scores a sequence on a backbone; this item has no sequence")
                resolved = sum(number is not None for number in numbering)
                if len(item.sequence) != resolved:
                    raise ItemError(f"the sequence has {len(item.sequence)} residues but chain {letter} has {resolved}")
                sequence = iter(item.sequence)
                mean, total = self.score_sequence(item.structure, letter,
                                                  "".join(next(sequence) if n is not None else "X" for n in numbering),
                                                  weights, noise)
            except ItemError as error:
                yield SequenceRecord(item_id=item.item_id, status="error", error=str(error))
                continue
            yield SequenceRecord(item_id=item.item_id, scores=[
                ScoreValue("proteinmpnn_ll", mean), ScoreValue("proteinmpnn_ll_total", total),
            ])

    def apply_seed(self, params: dict) -> None:
        """Seed torch when `seed` is given, so samples (and the decoding order scored) repeat."""
        if params.get("seed") is not None:
            import torch

            torch.manual_seed(int(params["seed"]))
