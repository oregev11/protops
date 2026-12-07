"""proteina: NVIDIA Proteina (Geffner et al., ICLR 2025) behind the protops model contract.

A flow-based generator of protein **backbones, C-alpha atoms only**: no sequence in. Output PDBs hold one CA per residue (written as ALA by
upstream's writer); protops stores them on a poly-Ala placeholder sequence, like rfdiffusion does with Gly. Follow it with a tool that can
start from a CA trace: proteinmpnn's recipe builds the missing N, C, O (`complete_backbone`). Needs a GPU for real lengths (a CPU run of a few
50-residue samples works).

One task, `generate`; what an input item means depends on `mode` (`--param mode=...`):

| mode | the item | needs | checkpoint |
|---|---|---|---|
| `unconditional` (default for a sequence) | a sequence; only its *length* (50-256) is used | nothing | `model=200m` (v1.1, default) or `60m` (v1.3) |
| `fold_class` | a sequence; only its length | `cath_code`, e.g. `3.40.x.x` | v1.1 (the fold-conditioned model) |
| `motif_scaffolding` (default for a structure) | the motif's PDB | `contigs`, e.g. `10-20/A14-25/15-30` | v1.7 (the motif model) |
| `autoguidance` | a sequence; only its length (50-256) | optional `cath_code` | v1.4 (400M) steered away from its early self v1.8; ODE, `guidance_weight` 2 |
| `long_chain` | a sequence; only its length (300-800) | nothing | v1.6 (long-chain model), noise 0.35, `max_batch` 1 |

Why a sequence is the item of the first two: a run with no inputs is rejected at submit today, the same reason `rfdiffusion`
takes one. `fold_class` takes the length from the item and the code from a param: upstream's own scripts draw the length from a
(length, CATH code) distribution instead, because not every fold occurs at every length (its README, "Fold class-conditional generation"),
so an odd pair is allowed here but may give a poor fold.

Params: `mode`, `num_samples` (default 1; drawn `max_batch` at a time, default 5), `seed` (5), `sampling` (`sde` default or `ode`),
`noise_scale` (SDE noise, 0.45), `model` (`200m`|`60m`, unconditional only), `cath_code` and `guidance_weight` (fold_class; 1 = conditional
sampling, above 1 = classifier-free guidance; autoguidance: default 2, optionally with `cath_code`), `contigs`, `motif_min_length`, `motif_max_length`, `segment_order` (motif_scaffolding,
RFdiffusion's contig grammar). A motif scaffold also carries `proteina_motif_rmsd` (A, CA of the motif residues after superposition on the input).

The model calls (`Sampler`) are small and swappable, so `build_job` and the task method are unit-tested with a fake
(tests/models/test_proteina.py), without weights or a GPU.

Example:
    >>> adapter = ProteinaAdapter(); adapter.load()
    >>> out = next(adapter.generate([SequenceRecord("1", "G" * 100)], {"num_samples": 2}))
    >>> out.structure_format, len(out.sequence)
    ('pdb', 100)
"""

import csv
import os
import re
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from protops_core import ScoreValue, SequenceRecord
from protops_model_harness import task

REPO_DIR = os.environ.get("PROTEINA_DIR", "/opt/proteina")  # the upstream repo, pinned in the Dockerfile
CKPT_DIR = os.environ.get("PROTEINA_CKPT_DIR", "/opt/proteina_ckpt")  # the checkpoints, baked into the image
CHECKPOINTS = {  # name -> file; the README of NVIDIA-Digital-Bio/proteina lists them all
    "200m": "proteina_v1.1_DFS_200M_tri.ckpt",   # ~200M transformer + ~15M triangle parameters: the default, and the fold-conditioned model
    "60m": "proteina_v1.3_DFS_60M_notri.ckpt",   # ~60M parameters, no triangle layers: faster, a little worse
    "motif": "proteina_v1.7_DFS_60M_notri_motif_scaffolding.ckpt",
    "400m": "proteina_v1.4_D21M_400M_tri.ckpt",   # autoguidance: the ~400M model trained on the 21M-structure set ...
    "weak": "proteina_v1.8_D21M_400M_tri_autoguidance.ckpt",   # ... and its early (10k steps) self, the "bad guide" that is steered away from
    "long": "proteina_v1.6_DFS_200M_notri_long_chain_generation.ckpt",   # 300-800 residues
}
LAZY = ("400m", "weak", "long")   # loaded on first use, not at startup (a GPU holds all the others at once; these are big or rare)
MODES = ("unconditional", "fold_class", "motif_scaffolding", "autoguidance", "long_chain")
DT = 0.0025                  # the step size every upstream inference config uses (400 steps)
MIN_LEN, MAX_LEN = 50, 256   # lengths the v1.1 model saw in training (upstream's fold buckets are 50-274); outside is untested
LONG_MIN, LONG_MAX = 300, 800   # what the long-chain model is meant for (upstream samples 300-800)
CATH = re.compile(r"^[1-9]\.(x|\d+)\.(x|\d+)\.(x|\d+)$")        # C.A.T.H; 'x' = not given
CONTIG_PART = re.compile(r"^(\d+(-\d+)?|[A-HJ-Z]\d+(-\d+)?)$")   # a scaffold length/range, or a motif chain+residues (upstream has no chain I)
MOTIF_PART = re.compile(r"^([A-HJ-Z])(\d+)(?:-(\d+))?$")


class ItemError(ValueError):
    """This item can't be run; the run continues (the item comes back with status="error")."""


@dataclass
class Job:
    """Everything one Proteina sampling call needs (what `Sampler.sample` takes). Built by `build_job`, so it is easy to test."""
    mode: str
    ckpt: str                       # file name under CKPT_DIR
    nsamples: int
    seed: int = 5
    max_batch: int = 5              # samples drawn at once: memory grows with length squared, so this, not the count, is the knob
    nres: int | None = None         # unconditional, fold_class
    cath_code: str | None = None    # fold_class: the code as given
    guidance_weight: float = 1.0
    ckpt_ag: str | None = None      # autoguidance: the weak checkpoint (file name under CKPT_DIR)
    autoguidance_ratio: float = 0.0  # 1 = all guidance from the weak model (autoguidance), 0 = none (classifier-free guidance only)
    sampling_mode: str = "sc"       # upstream's name: sc = SDE, vf = ODE
    noise_scale: float = 0.45
    motif: dict = field(default_factory=dict)   # motif_scaffolding: pdb text, contigs, min/max length, segment order


@dataclass
class Sample:
    """One backbone: its PDB text, and (motif_scaffolding) the contig as it was realized, e.g. `12/A13/20/A33-37/15`."""
    pdb: str
    contig: str | None = None


def residue_count(pdb: str) -> int:
    """The residues of a PDB, counted by its CA atoms."""
    return sum(1 for line in pdb.splitlines() if line.startswith("ATOM") and line[12:16].strip() == "CA")


def check_mode(params: dict, item: SequenceRecord) -> str:
    """The mode of this run: `params["mode"]`, or by what the item holds. `ValueError` for an unknown one:
    a wrong mode breaks the whole run, not one item."""
    mode = str(params.get("mode") or ("motif_scaffolding" if item.structure else "unconditional"))
    if mode not in MODES:
        raise ValueError(f"mode={mode!r}: use one of {', '.join(MODES)}")
    return mode


def cath_prefix(code: str) -> str:
    """The part of a CATH code that is given: `1.x.x.x` -> `1`, `3.40.x.x` -> `3.40`, `3.90.870.x` -> `3.90.870`. Raises `ItemError` for
    anything that is not C, C.A or C.A.T followed by x's (a homologous-superfamily code is too specific: Proteina is conditioned up to T).

    Example:
        >>> [cath_prefix(c) for c in ("1.x.x.x", "3.40.x.x", "3.90.870.x")]
        ['1', '3.40', '3.90.870']
    """
    code = code.strip()
    parts = code.split(".")
    pinned = [part for part in parts if part != "x"]
    if not CATH.match(code) or parts[:len(pinned)] != pinned or len(pinned) not in (1, 2, 3):
        raise ItemError(f"cath_code={code!r}: write it as C.A.T.x with x for the levels you leave open, e.g. 3.x.x.x, 3.40.x.x, 3.90.870.x")
    return ".".join(pinned)


def check_contigs(contigs: str) -> None:
    """Raises `ItemError` unless `contigs` is `/`-separated scaffold lengths (`15` or `10-20`) and motif pieces (`A14` or `A14-25`), with at
    least one motif piece. Upstream silently reads a motif on chain I as a scaffold and then crashes, so it is refused here."""
    parts = contigs.split("/")
    if not all(CONTIG_PART.match(part) for part in parts) or not any(MOTIF_PART.match(part) for part in parts):
        raise ItemError(f"contigs={contigs!r}: use scaffold lengths and motif pieces separated by /, e.g. 10-20/A14-25/15-30 (chain letters A-Z except I)")


def build_job(mode: str, item: SequenceRecord, params: dict) -> Job:
    """The sampling job of one item. Raises `ItemError` when this item lacks what the mode needs (or has a length outside 50-256)."""
    sampling = str(params.get("sampling", "ode" if mode == "autoguidance" else "sde")).lower()   # upstream's autoguidance config samples the ODE
    if sampling not in ("sde", "ode"):
        raise ValueError(f"sampling={sampling!r}: use sde or ode")
    job = Job(mode=mode, ckpt=CHECKPOINTS["200m"], nsamples=int(params.get("num_samples", 1)), seed=int(params.get("seed", 5)),
              max_batch=max(1, int(params.get("max_batch", 1 if mode == "long_chain" else 5))), sampling_mode="sc" if sampling == "sde" else "vf",
              noise_scale=float(params.get("noise_scale", 0.35 if mode == "long_chain" else 0.45)))
    if mode == "motif_scaffolding":
        if not item.structure:
            raise ItemError("motif_scaffolding needs a structure item (the motif's PDB)")
        if not params.get("contigs"):
            raise ItemError("motif_scaffolding needs the contigs param (e.g. 10-20/A14-25/15-30)")
        contigs = str(params["contigs"]).strip()
        check_contigs(contigs)
        job.ckpt = CHECKPOINTS["motif"]
        job.motif = {"pdb": item.structure, "contigs": contigs,
                     "min_length": params.get("motif_min_length"), "max_length": params.get("motif_max_length"),
                     "segment_order": str(params.get("segment_order", "A"))}
        return job
    job.nres = len(item.sequence or "")
    low, high = (LONG_MIN, LONG_MAX) if mode == "long_chain" else (MIN_LEN, MAX_LEN)
    if not low <= job.nres <= high:
        raise ItemError(f"{mode}: the design length is the item's sequence length ({job.nres}); this mode covers {low}-{high} residues")
    if mode == "long_chain":
        job.ckpt = CHECKPOINTS["long"]
        return job
    if mode == "autoguidance":
        job.ckpt, job.ckpt_ag, job.autoguidance_ratio = CHECKPOINTS["400m"], CHECKPOINTS["weak"], 1.0
        job.guidance_weight = float(params.get("guidance_weight", 2.0))
        if params.get("cath_code"):   # upstream also guides fold-conditioned sampling this way
            job.cath_code = str(params["cath_code"]).strip()
            cath_prefix(job.cath_code)
        return job
    if mode == "fold_class":
        if not params.get("cath_code"):
            raise ItemError("fold_class needs the cath_code param (e.g. 3.40.x.x)")
        job.cath_code = str(params["cath_code"]).strip()
        cath_prefix(job.cath_code)
        job.guidance_weight = float(params.get("guidance_weight", 1.0))
        return job
    model = str(params.get("model", "200m"))
    if model not in ("200m", "60m"):
        raise ValueError(f"model={model!r}: use 200m or 60m")
    job.ckpt = CHECKPOINTS[model]
    return job


# --- motif fidelity ---------------------------------------------------------------------------------------------------

def ca_by_residue(pdb: str) -> dict[tuple[str, int], np.ndarray]:
    """`{(chain, residue number): xyz}` of a PDB's CA atoms (the first one of a residue)."""
    found: dict[tuple[str, int], np.ndarray] = {}
    for line in pdb.splitlines():
        if line.startswith("ATOM") and line[12:16].strip() == "CA":
            found.setdefault((line[21], int(line[22:26])), np.array([float(line[30:38]), float(line[38:46]), float(line[46:54])]))
    return found


def motif_pieces(contigs: str) -> list[tuple[str, int, int]]:
    """The motif pieces of a contig string as `(chain, first, last)`, in order: `10-20/A14-25/15-30/B3` -> `[("A", 14, 25), ("B", 3, 3)]`."""
    pieces = []
    for part in contigs.split("/"):
        if match := MOTIF_PART.match(part):
            pieces.append((match[1], int(match[2]), int(match[3] or match[2])))
    return pieces


def motif_rmsd(pdb: str, motif_pdb: str, contigs: str, realized: str) -> float | None:
    """CA RMSD (A) of the motif residues in a generated backbone against the input motif, after the best superposition. `realized` is the
    contig upstream actually used (`12/A13/20/A33-37/15`: the motif pieces, renumbered to where they sit in the new chain). None when the two
    do not line up (a piece missing from the motif PDB, or fewer than 3 residues)."""
    reference = ca_by_residue(motif_pdb)
    generated = list(ca_by_residue(pdb).values())
    wanted = [(chain, number) for chain, first, last in motif_pieces(contigs) for number in range(first, last + 1)]
    placed = [number for _, first, last in motif_pieces(realized) for number in range(first, last + 1)]
    if len(wanted) != len(placed) or len(wanted) < 3 or any(key not in reference for key in wanted) or max(placed) > len(generated):
        return None
    a = np.array([generated[number - 1] for number in placed])
    b = np.array([reference[key] for key in wanted])
    a, b = a - a.mean(0), b - b.mean(0)
    u, _, vt = np.linalg.svd(a.T @ b)
    rotation = u @ np.diag([1, 1, np.sign(np.linalg.det(u @ vt))]) @ vt
    return float(np.sqrt((((a @ rotation) - b) ** 2).sum(1).mean()))


# --- the model --------------------------------------------------------------------------------------------------------

class Sampler:
    """The only code that touches Proteina itself (torch, lightning, the upstream package). Imports are inside the methods so the
    rest of this module, and its tests, need none of them."""

    def __init__(self) -> None:
        self.models: dict[str, object] = {}
        self.cath_vocabulary: dict[str, set[str]] = {}

    def device(self) -> str:
        import torch
        return "cuda" if torch.cuda.is_available() else "cpu"

    def model(self, ckpt: str):
        """The checkpoint, loaded once (they are 0.7-2.5 GB) onto the GPU when there is one."""
        if ckpt not in self.models:
            from proteinfoundation.proteinflow.proteina import Proteina
            self.models[ckpt] = Proteina.load_from_checkpoint(f"{CKPT_DIR}/{ckpt}").to(self.device()).eval()
        return self.models[ckpt]

    def load_cath_vocabulary(self) -> None:
        """The CATH classes the model knows, per level (`{"C": {"1", ...}, "A": {"3.40", ...}, "T": {...}}`): an unknown code would
        otherwise be read as 'no label' and give an unconditional-looking sample without an error."""
        import torch
        mapping = torch.load(f"{os.environ.get('DATA_PATH', '')}/pdb_raw/cath_label_mapping.pt")
        self.cath_vocabulary = {level: {str(key) for key in mapping[level]} for level in ("C", "A", "T")}

    def config(self, job: Job):
        """The inference config upstream's `predict_step` reads (what its inference_*.yaml files build). `autoguidance_ratio` is 0 unless the job
        names a weak checkpoint: upstream's default of 1 with `guidance_weight` above 1 would call an autoguidance network that is not loaded."""
        from omegaconf import OmegaConf
        return OmegaConf.create({
            "self_cond": False, "dt": DT, "fold_cond": bool(job.cath_code),
            "guidance_weight": job.guidance_weight, "autoguidance_ratio": job.autoguidance_ratio,
            "sampling_caflow": {"sampling_mode": job.sampling_mode, "sc_scale_noise": job.noise_scale, "sc_scale_score": 1.0,
                                "gt_mode": "1/t", "gt_p": 1.0, "gt_clamp_val": None},
            "schedule": {"schedule_mode": "log", "schedule_p": 2.0},
        })

    def sample(self, job: Job) -> list[Sample]:
        """Sample `job.nsamples` backbones, `job.max_batch` at a time. Calls `predict_step` itself, not a Lightning `Trainer`: the task runs
        on a worker thread, and the samples can be handed back as they are made."""
        import lightning as L
        import torch
        from torch.utils.data import DataLoader
        from proteinfoundation.utils.ff_utils.pdb_utils import write_prot_to_pdb
        L.seed_everything(job.seed)   # per call: a server runs many requests
        model = self.model(job.ckpt)
        model.configure_inference(self.config(job), nn_ag=self.model(job.ckpt_ag).nn if job.ckpt_ag else None)
        with tempfile.TemporaryDirectory() as folder:
            requests = self.requests(job, folder)
            contigs = self.realized_contigs(folder) if job.mode == "motif_scaffolding" else []
            samples: list[Sample] = []
            with torch.inference_mode():
                for batch in DataLoader(requests, batch_size=1):   # batch_size 1 is upstream's: one request = one parallel draw
                    batch = {key: value.to(self.device()) if hasattr(value, "to") else value for key, value in batch.items()}
                    for atom37 in model.predict_step(batch, 0).cpu():   # [n, 37, 3] per sample
                        path = f"{folder}/sample_{len(samples)}.pdb"
                        write_prot_to_pdb(atom37.numpy(), path, overwrite=True, no_indexing=True)
                        samples.append(Sample(Path(path).read_text(), contigs[len(samples)] if contigs else None))
            return samples[:job.nsamples]

    def requests(self, job: Job, folder: str):
        """The sampling requests: lengths (and CATH codes) for unconditional / fold_class, the motif for motif_scaffolding."""
        from torch.utils.data import Dataset

        class Requests(Dataset):   # the same item layout as upstream's GenDataset: nres, dt, nsamples, cath_code
            def __init__(self, items): self.items = items
            def __len__(self): return len(self.items)
            def __getitem__(self, index): return self.items[index]

        if job.mode == "motif_scaffolding":
            from proteinfoundation.motif_inference import GenMotifDataset
            Path(f"{folder}/motif.pdb").write_text(job.motif["pdb"])
            # upstream's parse_motif returns a bare mask (and GenMotifDataset then crashes) for nsamples == 1: ask for 2, keep the first
            old = os.getcwd()
            os.chdir(folder)   # GenMotifDataset writes motif_motif_info.csv into the cwd, with no way to redirect it
            try:
                return GenMotifDataset(dt=DT, nsamples=max(job.nsamples, 2), max_nsamples_per_batch=job.max_batch, contig_string=job.motif["contigs"],
                                       motif_pdb_path=f"{folder}/motif.pdb", motif_only=False, motif_task_name="motif",
                                       motif_min_length=job.motif["min_length"], motif_max_length=job.motif["max_length"],
                                       segment_order=job.motif["segment_order"])
            finally:
                os.chdir(old)
        items = []
        for start in range(0, job.nsamples, job.max_batch):
            count = min(job.max_batch, job.nsamples - start)
            item = {"nres": job.nres, "dt": DT, "nsamples": count}
            if job.cath_code:
                item["cath_code"] = [[job.cath_code] for _ in range(count)]   # one code per sample, as upstream's GenDataset
            items.append(item)
        return Requests(items)

    def realized_contigs(self, folder: str) -> list[str]:
        """The contig each motif sample was built from, in the order the samples come back (upstream sorts both by length)."""
        with open(f"{folder}/motif_motif_info.csv") as handle:
            return [row["contig"] for row in csv.DictReader(handle)]


class ProteinaAdapter:
    """Proteina: task `generate` returns `num_samples` CA-only backbone PDBs per item, on a poly-Ala sequence."""

    def __init__(self) -> None:
        self.sampler = Sampler()

    def load(self) -> None:
        """Check the files are in the image, then load every checkpoint (about 1.5 GB of weights) so a container that answers /health is
        ready: the first run does not pay for loading, and a broken checkpoint fails here, not mid-run."""
        data = os.environ.get("DATA_PATH", "")
        for path in [f"{CKPT_DIR}/{name}" for name in CHECKPOINTS.values()] + [f"{data}/pdb_raw/cath_label_mapping.pt"]:
            if not Path(path).exists():
                raise RuntimeError(f"{path} is missing (Proteina's weights and data files are baked into the image; DATA_PATH={data!r})")
        self.sampler.load_cath_vocabulary()
        for key, name in CHECKPOINTS.items():
            if key not in LAZY:
                self.sampler.model(name)

    def check_cath(self, code: str) -> None:
        """Raises `ItemError` for a code the model has no class for (the vocabulary is empty in unit tests: then nothing is checked)."""
        vocabulary = self.sampler.cath_vocabulary
        prefix = cath_prefix(code)
        level = {1: "C", 2: "A", 3: "T"}[prefix.count(".") + 1]
        if vocabulary and prefix not in vocabulary[level]:
            raise ItemError(f"cath_code={code!r}: the model has no {level}-level class {prefix!r}")

    @task("generate")
    def generate(self, items: list[SequenceRecord], params: dict) -> Iterator[SequenceRecord]:
        """`num_samples` backbones per item (`parent_id` = the item). An item the mode can't use, or one that ran out of GPU memory,
        comes back as an item error and the run carries on."""
        if int(params.get("num_samples", 1)) < 1:
            raise ValueError(f"num_samples={params.get('num_samples')}: ask for at least 1")
        for item in items:
            mode = check_mode(params, item)   # raises for a planned or unknown mode: the whole run is wrong
            try:
                job = build_job(mode, item, params)
                if job.cath_code:
                    self.check_cath(job.cath_code)
            except ItemError as exc:
                yield SequenceRecord(item_id=item.item_id, status="error", error=str(exc))
                continue
            try:
                samples = self.sampler.sample(job)
            except RuntimeError as exc:
                if "out of memory" not in str(exc).lower():
                    raise
                yield SequenceRecord(item_id=item.item_id, status="error",
                                     error="out of GPU memory: ask for fewer samples (num_samples, max_batch), a shorter length, or model=60m")
                continue
            except ValueError as exc:   # upstream refusing the contigs, e.g. no scaffold length fits motif_min/max_length
                if mode != "motif_scaffolding":
                    raise
                yield SequenceRecord(item_id=item.item_id, status="error", error=f"proteina refused this motif: {exc}")
                continue
            for sample in samples:
                scores = []
                if sample.contig and (rmsd := motif_rmsd(sample.pdb, item.structure, job.motif["contigs"], sample.contig)) is not None:
                    scores.append(ScoreValue("proteina_motif_rmsd", rmsd))
                yield SequenceRecord(item_id=None, parent_id=item.item_id, sequence="A" * residue_count(sample.pdb),
                                     structure=sample.pdb, structure_format="pdb", scores=scores)
