"""openfold3: OpenFold3 (0.5.1, OpenBind-0 weights) behind the protops model contract.

Folds a sequence into a 3D structure, like alphafold2: a `generate` task whose output keeps the
input's `item_id`, carries `structure` (PDB) and the confidence scores, and has no `parent_id` and no
`sequence`, so the orchestrator stores the structure against the input sequence and creates no second
sequence row (plan, "Fold output contract").

No alignment search. By default every query is written with `"use_msas": false`, so the model runs on the query alone
(no network, no sequence databases), the same mode as alphafold2 and comparable with it. Without an MSA
the structure is usually less accurate: read pLDDT before trusting a fold.
With the `msa` param (an a3m text, e.g. `--param msa=@dhaa.a3m`) every sequence of the run is folded with that precomputed
alignment instead: still offline, nothing is searched. It is meant for point mutants of one protein, so one wild-type
MSA serves them all; a sequence it does not fit (see `msa_problem`) comes back as an item error.

The one model call is `predict`, which runs `run_openfold predict` on a chunk of sequences (one query per
sequence, one process, so the weights load once per chunk). The task method only handles items, params and
per-item errors, so it is unit-tested with a fake model (tests/models/test_openfold3.py), without torch or weights.

Params (`--param`): `num_samples` (diffusion samples per sequence; the best by OpenFold3's own ranking score is
kept; default 1), `seed` (default 0), `low_mem` (true = the `low_mem` preset, for GPUs under ~32 GB; default false),
`msa` (a3m text, first row = the query; default none).

Example:
    >>> adapter = Openfold3Adapter(); adapter.load()
    >>> out = next(adapter.generate([SequenceRecord("1", "MQIFVKTLTGKTITLEVEPSDTIENVKAKIQ")], {"num_samples": 5}))
    >>> out.structure_format, [s.metric for s in out.scores]
    ('pdb', ['openfold3_plddt_mean', 'openfold3_ptm'])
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

CACHE_DIR = os.environ.get("OPENFOLD_CACHE", "/opt/openfold3")  # the weights, baked into the image
CHECKPOINT = "of3-ob-2025-06-30-174k.pt"  # the OpenBind-0 weights INFO.version names: a second .pt in the cache must not change them
CHUNK = 16  # sequences per run_openfold call
MSA_FILE = "colabfold_main.a3m"  # OpenFold3 picks a main MSA by file stem (aln_order); `msa.a3m` is refused: "None of the alignments ... can be used"
MSA_MIN_IDENTITY = 0.9  # OpenFold3's own rule (MIN_QUERY_ROW_IDENTITY): a wild-type MSA may be reused for point mutants


@dataclass(frozen=True)
class Fold:
    """One folded sequence: the PDB text and the model's confidence (mean pLDDT on 0-100, pTM on 0-1)."""

    pdb: str
    plddt_mean: float
    ptm: float


def runner_yaml(seed: int, low_mem: bool, on_gpu: bool) -> str:
    """The run config: PDB output, one seed, and (without a GPU) the CPU accelerator with the Triton kernels off."""
    lines = ["experiment_settings:", f"  seeds: [{seed}]", "output_writer_settings:", "  structure_format: pdb"]
    if not on_gpu:   # the Triton kernels (on by default) need a GPU: without one the run dies in a kernel launch
        lines += ["pl_trainer_args:", "  accelerator: cpu", "  devices: 1"]
    lines += ["model_update:"]
    lines += ["  presets: [predict, low_mem]"] if low_mem else []
    lines += ["  custom: {settings: {memory: {eval: {use_triton_triangle_kernels: %s}}}}" % str(on_gpu).lower()]
    return "\n".join(lines) + "\n"


def msa_query_row(msa: str) -> str:
    """The first sequence of an a3m text as plain residues: gaps and lowercase insertions dropped."""
    lines = [line.strip() for line in msa.splitlines() if line.strip()]
    if not lines or not lines[0].startswith(">"):
        raise ValueError("msa is not an a3m text: it must start with a '>' header line")
    row = next((line for line in lines[1:] if not line.startswith(">")), "")
    return "".join(c for c in row if c.isupper())


def msa_problem(sequence: str, query_row: str) -> str | None:
    """Why `sequence` cannot be folded with an MSA whose query row is `query_row` (None = it can): a different
    length, or under 90% identity (the rule OpenFold3 applies, so we say it before the model does)."""
    if len(sequence) != len(query_row):
        return f"the msa query row has {len(query_row)} residues, this sequence {len(sequence)}"
    differ = sum(a != b for a, b in zip(sequence.upper(), query_row))
    if differ > 1 and 1 - differ / len(sequence) < MSA_MIN_IDENTITY:   # the same arithmetic as OpenFold3's is_tolerated_query_row
        return f"only {len(sequence) - differ} of {len(sequence)} residues match the msa query row (need {MSA_MIN_IDENTITY:.0%})"
    return None


def build_queries(sequences: list[str], msa_path: str | None) -> dict:
    """run_openfold's query.json: one single-chain protein query per sequence, with the one MSA file given to all or none."""
    queries = {}
    for i, sequence in enumerate(sequences):
        chain = {"molecule_type": "protein", "chain_ids": "A", "sequence": sequence}
        if msa_path:
            chain["main_msa_file_paths"] = msa_path
        queries[f"s{i}"] = {"use_msas": bool(msa_path), "chains": [chain]}
    return {"queries": queries}


class Openfold3Adapter:
    """OpenFold3 (no MSA unless the `msa` param is given): task `generate` returns a PDB per sequence, with `openfold3_plddt_mean` and `openfold3_ptm`."""

    checkpoint: str | None = None

    def load(self) -> None:
        """Locate the baked checkpoint (`OPENFOLD_CKPT`, else `CHECKPOINT` in the cache). run_openfold loads it per call."""
        path = os.environ.get("OPENFOLD_CKPT", f"{CACHE_DIR}/{CHECKPOINT}")
        if not os.path.isfile(path):
            raise RuntimeError(f"no OpenFold3 checkpoint at {path} (it is baked into the image at build time)")
        self.checkpoint = path

    # --- the model call ---------------------------------------------------------------

    def predict(self, sequences: list[str], num_samples: int, seed: int, low_mem: bool, msa: str | None = None) -> list[Fold | str]:
        """Fold `sequences` in one `run_openfold predict` call, all with the a3m text `msa` when given (else without an MSA). A sequence it produced nothing for gets the reason
        (a string) instead: run_openfold logs a failed query, e.g. out of memory, and exits 0, so the other folds stay valid."""
        import torch   # only the real model needs it (the tests fake `predict`)
        with tempfile.TemporaryDirectory() as folder:
            msa_path = None
            if msa:   # the extension picks the parser, the stem the MSA slot (MSA_FILE)
                msa_path = f"{folder}/{MSA_FILE}"
                with open(msa_path, "w") as handle:
                    handle.write(msa)
            with open(f"{folder}/query.json", "w") as handle:
                json.dump(build_queries(sequences, msa_path), handle)
            with open(f"{folder}/runner.yml", "w") as handle:
                handle.write(runner_yaml(seed, low_mem, on_gpu=torch.cuda.is_available()))
            # Offline on purpose: the checkpoint is given by path (no download), no MSA server (a given MSA is a local file), no templates.
            # PYTHONPATH is dropped because this wrapper's folder is also called `openfold3` and would hide the real package.
            env = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
            try:
                done = subprocess.run(
                    ["run_openfold", "predict", "--query-json", f"{folder}/query.json", "--output-dir", f"{folder}/out",
                     "--inference-ckpt-path", self.checkpoint, "--runner-yaml", f"{folder}/runner.yml",
                     "--use-msa-server", "False", "--use-templates", "False", "--num-diffusion-samples", str(num_samples)],
                    check=True, capture_output=True, text=True, cwd=folder, env=env)
            except subprocess.CalledProcessError as exc:   # keep the reason (out of memory, bad sequence): it is in stderr
                raise RuntimeError(f"run_openfold failed (exit {exc.returncode}): {exc.stderr[-1500:].strip()}") from exc
            reason = self.failure_reason(folder, done.stderr)
            return [self.read(folder, f"s{i}", seed) or reason for i in range(len(sequences))]

    @staticmethod
    def failure_reason(folder: str, stderr: str = "") -> str:
        """The end of run_openfold's error log (it holds the traceback of the failed query), read before the folder goes away;
        without that log, the end of its stderr (a bad MSA is only reported there, and the run still exits 0).
        One reason per chunk: every item that got no fold is given this same text, whichever query it belongs to."""
        logs = sorted(glob.glob(f"{folder}/out/logs/predict_err_rank*.log"))
        if not logs:
            if not stderr.strip():
                return "run_openfold wrote no structure and no error log"
            return "run_openfold wrote no structure: " + stderr[-600:].strip()
        with open(logs[0]) as handle:
            return "run_openfold failed this query: " + handle.read()[-600:].strip()

    @staticmethod
    def read(folder: str, name: str, seed: int) -> Fold | None:
        """The best-ranked sample of query `name` from run_openfold's output folder."""
        best = None
        for path in glob.glob(f"{folder}/out/{name}/seed_{seed}/{name}_seed_{seed}_sample_*_confidences_aggregated.json"):
            with open(path) as handle:
                data = json.load(handle)
            pdb = path.replace("_confidences_aggregated.json", "_model.pdb")
            if os.path.exists(pdb) and (best is None or data["sample_ranking_score"] > best[0]):
                best = (data["sample_ranking_score"], pdb, data)
        if best is None:
            return None
        with open(best[1]) as handle:
            return Fold(handle.read(), float(best[2]["avg_plddt"]), float(best[2]["ptm"]))

    # --- the task ---------------------------------------------------------------------

    @task("generate")
    def generate(self, items: list[SequenceRecord], params: dict) -> Iterator[SequenceRecord]:
        """One structure per input sequence, with its confidence; an item without a sequence, or one
        OpenFold3 failed on (out of memory, say), comes back as an item error with the reason, and the run carries on."""
        samples, seed = int(params.get("num_samples", 1)), int(params.get("seed", 0))
        low_mem = str(params.get("low_mem", False)).lower() in ("1", "true", "yes")
        msa = params.get("msa") or None
        if msa is not None and not isinstance(msa, str):
            raise ValueError("msa must be an a3m text (use --param msa=@file.a3m)")
        if samples < 1:
            raise ValueError(f"num_samples={samples}: need at least 1")
        query_row = msa_query_row(msa) if msa else None   # a bad msa fails the whole run, before any fold
        folded: dict[int, Fold | str] = {}
        todo = []   # positions in `items` to fold
        for i, item in enumerate(items):
            problem = msa_problem(item.sequence, query_row) if item.sequence and query_row else None
            if problem:
                folded[i] = problem
            elif item.sequence:
                todo.append(i)
        for start in range(0, len(todo), CHUNK):
            chunk = todo[start:start + CHUNK]
            folded.update(zip(chunk, self.predict([items[i].sequence for i in chunk], samples, seed, low_mem, msa)))
        for i, item in enumerate(items):
            if not item.sequence:
                yield SequenceRecord(item_id=item.item_id, status="error", error="openfold3 folds sequences; this item has none")
            elif isinstance(folded[i], str):   # the reason
                yield SequenceRecord(item_id=item.item_id, status="error", error=f"openfold3 produced no structure: {folded[i]}")
            else:
                fold = folded[i]
                yield SequenceRecord(item_id=item.item_id, structure=fold.pdb, structure_format="pdb", scores=[
                    ScoreValue("openfold3_plddt_mean", fold.plddt_mean), ScoreValue("openfold3_ptm", fold.ptm),
                ])
