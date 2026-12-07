"""rfdiffusion: RFdiffusion v1.1.0 (Watson et al., Nature 2023) behind the protops model contract.

De novo backbone generation: a diffusion model that draws protein backbones. The output is a backbone-only
PDB (N, CA, C, O; every residue named GLY). Sequences come next from `proteinmpnn`, and `alphafold2`
folds them to check the design.

One task, `generate`; what an input item means depends on `mode`:

| mode | the item | needs | notes |
|---|---|---|---|
| `unconditional` | a sequence; only its *length* is used | nothing (`contigs` overrides) | default for a sequence item |
| `partial_diffusion` | a backbone | nothing (`contigs` defaults to the whole chain) | noises it `partial_T` steps and denoises: variants of the input; default for a structure item |
| `motif_scaffolding` | the motif's PDB | `contigs`, e.g. `10-40/A163-181/10-40` | builds a scaffold around the kept residues |
| `binder` | the target's PDB | `contigs`, e.g. `A1-150/0 70-100`; `hotspot_res`, e.g. `A30,A33` | uses the Complex_base checkpoint |
| `symmetric`, `fold_conditioned` | - | - | future versions: they raise `NotImplementedError` (see FUTURE) |

Why a sequence is the unconditional item: a run with no inputs is rejected at submit today, so the item carries
the design length. Each output is stored on a poly-Gly placeholder sequence (the page writer hangs a structure on a
sequence); the real sequence is `proteinmpnn`'s output for that structure.

The one model call is `run_inference` (the repo's `scripts/run_inference.py` through a subprocess). The task
method and `build_overrides` only handle items, params and per-item errors, so they are unit-tested with a fake
(tests/models/test_rfdiffusion.py) without a GPU or weights.

Params (`--param`): `mode`, `contigs`, `num_samples` (default 1), `hotspot_res` (binder), `partial_T` (default 20),
`steps` (diffusion steps `diffuser.T`, default 50), `deterministic` (true: RFdiffusion's fixed seed).

Example:
    >>> adapter = RfdiffusionAdapter(); adapter.load()
    >>> out = next(adapter.generate([SequenceRecord("1", "G" * 100)], {"num_samples": 2}))
    >>> out.structure_format, len(out.sequence)
    ('pdb', 100)
"""

import os
import re
import subprocess
import tempfile
from collections.abc import Iterator
from pathlib import Path

from protops_core import SequenceRecord
from protops_model_harness import task

MODEL_DIR = os.environ.get("RFDIFFUSION_DIR", "/opt/RFdiffusion")  # the repo, pinned in the Dockerfile
WEIGHTS = f"{MODEL_DIR}/models"  # Base_ckpt.pt and Complex_base_ckpt.pt, baked into the image
MODES = ("unconditional", "partial_diffusion", "motif_scaffolding", "binder")
INPUT_PDB = "{input_pdb}"  # stands for the item's PDB file in the overrides; run_inference writes the file and fills it in
FUTURE = {  # modes that are planned: name -> what it will do
    "symmetric": "symmetric oligomers",
    "fold_conditioned": "fold conditioning",
}


class ItemError(ValueError):
    """This item can't be run; the run continues (the item comes back with status="error")."""


def residue_count(pdb: str) -> int:
    """The residues of a PDB, counted by its CA atoms."""
    return sum(1 for line in pdb.splitlines() if line.startswith("ATOM") and line[12:16].strip() == "CA")


def check_mode(params: dict, item: SequenceRecord) -> str:
    """The mode of this run: `params["mode"]`, or by what the item holds. Raises `NotImplementedError` for a
    future mode and `ValueError` for an unknown one: a wrong mode breaks the whole run, not one item."""
    mode = str(params.get("mode") or ("partial_diffusion" if item.structure else "unconditional"))
    if mode in FUTURE:
        raise NotImplementedError(f"rfdiffusion mode={mode!r} ({FUTURE[mode]}) is a future version, not implemented yet")
    if mode not in MODES:
        raise ValueError(f"mode={mode!r}: use one of {', '.join(MODES)}")
    return mode


def build_overrides(mode: str, item: SequenceRecord, params: dict) -> list[str]:
    """The Hydra overrides of one `run_inference.py` call (without the output prefix and design count).
    Raises `ItemError` when this item lacks what the mode needs."""
    contigs = str(params["contigs"]).strip() if params.get("contigs") else None
    overrides = [f"diffuser.T={int(params.get('steps', 50))}"]
    if params.get("deterministic"):
        overrides.append("inference.deterministic=True")
    if mode == "unconditional":
        length = len(item.sequence or "")
        if not (contigs or length):
            raise ItemError("unconditional: give the design length as the item's sequence, or set contigs (e.g. 80-120)")
        # RFdiffusion's default input_pdb is relative to the installed package, where examples/ is absent (RUN-67); it is
        # read even when nothing is conditioned on it, so point it at the repo's copy.
        return overrides + [f"inference.input_pdb={MODEL_DIR}/examples/input_pdbs/1qys.pdb",
                            f"contigmap.contigs=[{contigs or f'{length}-{length}'}]"]
    if not item.structure:
        raise ItemError(f"{mode} needs a structure item")
    overrides.append(f"inference.input_pdb={INPUT_PDB}")
    if mode == "partial_diffusion":
        contigs = contigs or "/".join(f"{c}1-{n}" for c, n in chain_lengths(item.structure))
        return overrides + [f"contigmap.contigs=[{contigs}]", f"diffuser.partial_T={int(params.get('partial_T', 20))}"]
    if not contigs:
        raise ItemError(f"{mode} needs the contigs param (e.g. 10-40/A163-181/10-40)")
    overrides.append(f"contigmap.contigs=[{contigs}]")
    if mode == "binder":
        if not params.get("hotspot_res"):
            raise ItemError("binder needs the hotspot_res param (e.g. A30,A33)")
        overrides += [f"ppi.hotspot_res=[{str(params['hotspot_res']).replace(' ', '')}]",
                      f"inference.ckpt_override_path={WEIGHTS}/Complex_base_ckpt.pt"]
    return overrides


def chain_lengths(pdb: str) -> list[tuple[str, int]]:
    """`[("A", 120)]`: each chain's residue count, by its CA atoms, in file order."""
    counts: dict[str, int] = {}
    for line in pdb.splitlines():
        if line.startswith("ATOM") and line[12:16].strip() == "CA":
            counts[line[21]] = counts.get(line[21], 0) + 1
    return list(counts.items())


class RfdiffusionAdapter:
    """RFdiffusion: task `generate` returns `num_samples` backbone PDBs per item, on a poly-Gly sequence."""

    def load(self) -> None:
        """Check the repo and the checkpoints are in the image (they are baked in at build time)."""
        for path in (f"{MODEL_DIR}/scripts/run_inference.py", f"{WEIGHTS}/Base_ckpt.pt", f"{WEIGHTS}/Complex_base_ckpt.pt"):
            if not Path(path).exists():
                raise RuntimeError(f"{path} is missing (RFdiffusion and its weights are baked into the image)")

    # --- the model call ---------------------------------------------------------------

    def run_inference(self, overrides: list[str], pdb: str | None, num_designs: int) -> list[str]:
        """Run RFdiffusion once; the PDB text of each design it wrote (the order it made them)."""
        with tempfile.TemporaryDirectory() as folder:
            if pdb:
                Path(f"{folder}/input.pdb").write_text(pdb)
                overrides = [o.replace(INPUT_PDB, f"{folder}/input.pdb") for o in overrides]
            command = ["python", f"{MODEL_DIR}/scripts/run_inference.py", f"inference.output_prefix={folder}/out",
                       f"inference.num_designs={num_designs}", f"inference.model_directory_path={WEIGHTS}", *overrides]
            # No PYTHONPATH for the child: it holds /app, where this wrapper's own `rfdiffusion` package would shadow
            # upstream's (`from rfdiffusion.util import ...` -> ModuleNotFoundError; RUN-59).
            env = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
            try:
                subprocess.run(command, check=True, capture_output=True, text=True, cwd=MODEL_DIR, env=env)
            except subprocess.CalledProcessError as exc:   # keep the reason (out of memory, bad contigs): it is in stderr
                raise RuntimeError(f"run_inference.py failed (exit {exc.returncode}): {exc.stderr[-1500:].strip()}") from exc
            files = sorted(Path(folder).glob("out_*.pdb"), key=lambda p: int(re.search(r"out_(\d+)\.pdb$", p.name).group(1)))
            return [file.read_text() for file in files]

    # --- the task ---------------------------------------------------------------------

    @task("generate")
    def generate(self, items: list[SequenceRecord], params: dict) -> Iterator[SequenceRecord]:
        """`num_samples` backbones per item (`parent_id` = the item); an item the mode can't use, or one
        RFdiffusion produced nothing for, comes back as an item error and the run carries on."""
        num_samples = int(params.get("num_samples", 1))
        if num_samples < 1:
            raise ValueError(f"num_samples={num_samples}: ask for at least 1")
        for item in items:
            mode = check_mode(params, item)   # raises for a future or unknown mode: the whole run is wrong
            try:
                designs = self.run_inference(build_overrides(mode, item, params), item.structure, num_samples)
            except ItemError as exc:
                yield SequenceRecord(item_id=item.item_id, status="error", error=str(exc))
                continue
            if not designs:
                yield SequenceRecord(item_id=item.item_id, status="error", error="rfdiffusion produced no design for this item")
            for pdb in designs:
                yield SequenceRecord(item_id=None, parent_id=item.item_id, sequence="G" * residue_count(pdb),
                                     structure=pdb, structure_format="pdb")
