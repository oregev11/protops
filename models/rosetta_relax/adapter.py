"""rosetta_relax: Rosetta FastRelax (via PyRosetta) behind the protops model contract.

LICENSE NOTICE: Rosetta / PyRosetta is free only for ACADEMIC and NON-PROFIT use. Commercial users need a proper
Rosetta license from the University of Washington (RosettaCommons licensing, https://www.rosettacommons.org/).
protops does not ship PyRosetta: you build this image yourself and accept the license while doing so.

Backbone relaxation: a structure in, the relaxed structure out. Relax is a `generate` task whose output is a PDB
(like the AlphaFold2 fold wrapper): each output keeps the input's `item_id`, carries `structure` and the Rosetta
scores, and has no `sequence` or `parent_id`, so the orchestrator stores the relaxed structure against the input
item and creates no sequence row.

FastRelax repeats packing and minimization of sidechains and backbone while ramping the repulsive term, with the
`ref2015` score function. By default the backbone is held near the input (`constrain_to_start`), the usual
choice to clean up a designed or predicted model without drifting from it.

The one model call is `relax`; it runs in a one-process PyRosetta worker (see `load()`), not in the server's own process.
The task method only handles items, params and per-item errors, so it is unit-tested with a fake model
(tests/models/test_rosetta_relax.py) without PyRosetta.

Params (`--param`): `nstruct` (default 1; each relaxed model is its own output, with its own score), `constrain_to_start`
(default true), `max_iter` (minimizer iterations, default 200), `seed` (default 0; model i uses seed + i),
`scorefxn` (`ref2015` default, or `ref2015_cart`).

Scores: `rosetta_relax_total_score` (Rosetta energy units, lower = better; the start restraints are removed before
scoring, so it is comparable with and without `constrain_to_start`) and `rosetta_relax_rmsd_to_input`
(CA RMSD to the input, in angstrom).

Example:
    >>> adapter = RosettaRelaxAdapter(); adapter.load()
    >>> out = next(adapter.generate([SequenceRecord("1", structure=pdb_text)], {"nstruct": 1}))
    >>> out.structure_format, [s.metric for s in out.scores]
    ('pdb', ['rosetta_relax_total_score', 'rosetta_relax_rmsd_to_input'])
"""

import logging
from collections.abc import Iterator
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from multiprocessing import get_context
from dataclasses import dataclass

from protops_core import ScoreValue, SequenceRecord
from protops_model_harness import task

log = logging.getLogger(__name__)

LICENSE_NOTICE = ("Rosetta/PyRosetta is free only for academic and non-profit use. Commercial users need a proper "
                  "Rosetta license (University of Washington / RosettaCommons licensing).")


# Score functions verified to load and relax on the real image without extra init flags. `talaris2014` and `beta_nov16` need
# `-restore_talaris_behavior` / `-corrections::beta_nov16` at init, so they fail here: better a clear error up front.
SCOREFXNS = ("ref2015", "ref2015_cart")


def as_bool(value: object) -> bool:
    """`--param constrain_to_start=false` arrives as the string 'false'."""
    return value if isinstance(value, bool) else str(value).strip().lower() not in ("false", "0", "no", "off")


@dataclass(frozen=True)
class Relaxed:
    """One relaxed model: the PDB text, its Rosetta energy, and its CA RMSD to the input."""

    pdb: str
    total_score: float
    rmsd: float


class ItemError(ValueError):
    """This item can't be relaxed; the run continues (the item comes back with status="error")."""


def _init_worker() -> None:
    """Runs once in the worker process, on its main thread: start PyRosetta."""
    import pyrosetta  # only in the model image, which the user builds under their own Rosetta license

    pyrosetta.init("-mute all")


def _ready() -> bool:
    """A no-op for the worker to run: submitting it makes the pool start its process (and run `_init_worker`) right away."""
    return True


def _constrain_to_start(on: bool) -> None:
    """Hold the backbone near the input (Rosetta's `-relax:constrain_relax_to_start_coords`), switched per relax.

    Not `FastRelax.constrain_relax_to_start_coords(on)`: in this PyRosetta build that setter changes nothing (measured on
    1CRN: identical results on and off), while the global option does (0.35 A vs 0.64 A CA RMSD to the input).
    """
    from pyrosetta.rosetta.basic.options import set_boolean_option

    set_boolean_option("relax:constrain_relax_to_start_coords", on)


def _relax(pdb_text: str, scorefxn: str, constrain_to_start: bool, max_iter: int, seed: int) -> Relaxed:
    """FastRelax one structure inside the worker process; raises ItemError when PyRosetta can't read it."""
    import pyrosetta
    from pyrosetta.rosetta.core.scoring import CA_rmsd
    from pyrosetta.rosetta.protocols.relax import FastRelax

    pyrosetta.rosetta.numeric.random.rg().set_seed(seed)
    pose = pyrosetta.Pose()
    try:
        pyrosetta.rosetta.core.import_pose.pose_from_pdbstring(pose, pdb_text)
    except RuntimeError as exc:
        raise ItemError(f"PyRosetta could not read the structure: {exc}") from exc
    if pose.total_residue() == 0:
        raise ItemError("the structure has no residues PyRosetta can read")
    start = pose.clone()
    _constrain_to_start(constrain_to_start)
    fast_relax = FastRelax(pyrosetta.create_score_function(scorefxn))
    fast_relax.max_iter(max_iter)
    fast_relax.apply(pose)
    pose.remove_constraints()  # the start-coordinate restraints must not leak into the reported energy
    total = float(pyrosetta.create_score_function(scorefxn)(pose))  # a fresh, restraint-free score: comparable across runs
    out = pyrosetta.rosetta.std.ostringstream()  # not pyrosetta.distributed.io.to_pdbstring: it needs traitlets and dask
    pose.dump_pdb(out)
    return Relaxed(out.str(), total, float(CA_rmsd(start, pose)))


class RosettaRelaxAdapter:
    """Rosetta FastRelax: task `generate` returns a relaxed PDB per input structure (x `nstruct`),
    with `rosetta_relax_total_score` and `rosetta_relax_rmsd_to_input`."""

    # Overridable in tests (module-level so a worker process can import them).
    start_method = "spawn"
    worker_init = staticmethod(_init_worker)
    worker_relax = staticmethod(_relax)
    _worker: ProcessPoolExecutor | None = None

    def load(self) -> None:
        """Start the PyRosetta worker process once. The license notice is logged every time, on purpose.

        PyRosetta runs in its own process, not in a thread of the server: its state (the random generator above all) is
        per thread, so init and every relax must share one thread (any other one segfaults), and FastRelax holds the
        Python GIL for its whole run, which would freeze the HTTP server (/health, /results, cancel) for minutes.
        A one-worker process pool gives both: init and relax run on the worker's main thread; the server stays live.
        """
        log.warning("LICENSE: %s", LICENSE_NOTICE)
        self._start_worker()

    def _start_worker(self) -> None:
        """A fresh one-process pool, started and initialised now (before /health says ok, or before the next item after a crash)."""
        if self._worker is not None:
            self._worker.shutdown(wait=False, cancel_futures=True)  # the broken pool: drop it before replacing it
        self._worker = ProcessPoolExecutor(max_workers=1, mp_context=get_context(self.start_method), initializer=self.worker_init)
        self._worker.submit(_ready).result()

    # --- the model call ---------------------------------------------------------------

    def relax(self, pdb_text: str, scorefxn: str, constrain_to_start: bool, max_iter: int, seed: int) -> Relaxed:
        """FastRelax one structure in the worker process; raises ItemError when PyRosetta can't read it or crashes on it.

        A crash (a segfault in Rosetta) kills the worker and leaves its pool broken for good, so the pool is replaced: this item
        fails, the next ones run on a fresh worker.
        """
        if self._worker is None:
            raise RuntimeError("RosettaRelaxAdapter.load() must run before relax()")
        try:
            return self._worker.submit(self.worker_relax, pdb_text, scorefxn, constrain_to_start, max_iter, seed).result()
        except BrokenProcessPool as exc:
            log.error("the PyRosetta worker crashed; starting a new one")
            self._start_worker()
            raise ItemError(f"the PyRosetta worker crashed on this structure: {exc}") from exc

    # --- the task ---------------------------------------------------------------------

    @task("generate")
    def generate(self, items: list[SequenceRecord], params: dict) -> Iterator[SequenceRecord]:
        nstruct = int(params.get("nstruct", 1))
        scorefxn = str(params.get("scorefxn", "ref2015"))
        constrain = as_bool(params.get("constrain_to_start", True))
        max_iter = int(params.get("max_iter", 200))
        seed = int(params.get("seed", 0))
        if nstruct < 1:
            raise ValueError(f"nstruct must be at least 1, got {nstruct}")
        if max_iter < 1:
            raise ValueError(f"max_iter must be at least 1, got {max_iter}")
        if scorefxn not in SCOREFXNS:
            raise ValueError(f"scorefxn must be one of {', '.join(SCOREFXNS)}, got {scorefxn!r}")
        for item in items:
            if not item.structure:
                yield SequenceRecord(item_id=item.item_id, status="error",
                                     error="Rosetta relax needs a structure; this item has none")
                continue
            for i in range(nstruct):
                try:
                    result = self.relax(item.structure, scorefxn, constrain, max_iter, seed + i)
                except ItemError as exc:
                    yield SequenceRecord(item_id=item.item_id, status="error", error=str(exc))
                    break
                yield SequenceRecord(item_id=item.item_id, structure=result.pdb, structure_format="pdb",
                                     scores=[ScoreValue("rosetta_relax_total_score", result.total_score),
                                             ScoreValue("rosetta_relax_rmsd_to_input", result.rmsd)])
