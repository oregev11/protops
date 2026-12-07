"""Dev-only demo data for the `seed` role.

Fills every table with one small, realistic pipeline story:
crambin (PDB 1CRN): its structure file, paired with its one chain's
sequence as a reference (the pairing a user would make; protops itself
never derives a sequence from a structure),
an ESM2 `generate` run that produced point-mutant variants (one chained
off another), and an ESM2 `score` run that scored the reference and
every variant.

Idempotent: re-running `seed()` never duplicates rows — it checks for
the fixed demo id before inserting.
"""

import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from protops_catalog.formats.pdb import parse_pdb
from protops_catalog.store import put_structure
from protops_core import SequenceRecord
from protops_db import kinds
from protops_db.database import get_database_url, make_engine, make_session_factory
from protops_db.models import Run, RunInput, RunInputPart, Score, SequenceRow
from protops_storage import StorageBackend, get_storage

# ...0001 was the older single demo row; a new id lets DBs seeded with it pick this data up.
DEMO_SEQUENCE_ID = uuid.UUID("00000000-0000-0000-0000-000000000002")
DEMO_PDB = Path(__file__).parent / "seed_data" / "1crn.pdb"
MODEL = ("esm2", "esm2_t33_650M_UR50D")

# variant name -> (parent variant or None for the reference, point mutations)
VARIANTS = {
    "v1": (None, ["V8I"]),
    "v2": (None, ["N12D", "F13Y"]),
    "v3": (None, ["E23Q"]),
    "v4": ("v2", ["T28S"]),  # derived chained off derived
}
# esm_pll per sequence ("ref" = the reference)
ESM_PLL = {"ref": -48.2, "v1": -47.9, "v2": -49.6, "v3": -48.8, "v4": -50.1}


def mutate(sequence: str, mutations: list[str]) -> str:
    """Apply 1-based point mutations like `V8I`, checking the wild-type residue."""
    residues = list(sequence)
    for m in mutations:
        wild, pos, new = m[0], int(m[1:-1]), m[-1]
        if residues[pos - 1] != wild:
            raise ValueError(f"{m}: residue {pos} is {residues[pos - 1]}, not {wild}")
        residues[pos - 1] = new
    return "".join(residues)


def seed(database_url: str | None = None, storage: StorageBackend | None = None) -> None:
    engine = make_engine(database_url or get_database_url())
    session_factory = make_session_factory(engine)
    with session_factory() as session:
        if session.get(SequenceRow, DEMO_SEQUENCE_ID) is not None:
            return  # already seeded
        storage = storage or get_storage()
        now = datetime.now(timezone.utc)

        pdb_text = DEMO_PDB.read_text()
        crambin = parse_pdb(pdb_text)
        (chain,) = crambin.chains  # 1CRN has one chain, A
        reference = SequenceRow.from_record(SequenceRecord(
            item_id=None,
            sequence=chain.sequence,
            source="pdb",
            organism=crambin.metadata.get("organism"),
            annotations={"pdb_id": crambin.metadata.get("pdb_id"), "chain": chain.id},
        ))
        reference.id = DEMO_SEQUENCE_ID
        structure = put_structure(session, storage, reference, pdb_text, "pdb")

        # Each variant is produced for one run input item (IPT-n), whose part names the
        # sequence it was derived from — the link that used to be `parent_id`.
        # Ids are set up front: an input item points at a variant that a later item made.
        generate = _run("generate", {"num_samples": len(VARIANTS), "temperature": 1.0}, now - timedelta(hours=2))
        rows, inputs = {"ref": reference}, []
        variants = []
        for n, (name, (parent, mutations)) in enumerate(VARIANTS.items(), start=1):
            parent_row = rows[parent or "ref"]
            item = _input(generate, n, parent_row)
            inputs.append(item)
            rows[name] = SequenceRow.new_derived(
                mutate(parent_row.sequence, mutations), run_id=generate.id, input_item_id=item.id
            )
            rows[name].id = uuid.uuid4()
            variants.append(rows[name])

        score = _run("score", {"metrics": ["esm_pll"]}, now - timedelta(hours=1))
        scores = []
        for n, (name, value) in enumerate(ESM_PLL.items(), start=1):
            item = _input(score, n, rows[name])
            inputs.append(item)
            # sequence_id, not the relationship: that would cascade the score into the session
            # with the reference row, before the input item it points at is flushed.
            scores.append(Score(run_id=score.id, input_item_id=item.id, sequence_id=rows[name].id,
                                metric="esm_pll", value=value))

        # Runs, then their input items, then the outputs that point at those items.
        session.add_all([reference, structure, generate, score])
        session.flush()
        session.add_all(inputs)
        session.flush()
        session.add_all([*variants, *scores])
        session.flush()
        generate.processed_count = 1
        generate.produced_count = generate.total_expected = len(variants)
        score.processed_count = score.total_expected = len(rows)
        score.produced_count = len(scores)
        session.commit()


def _run(task: str, params: dict, created_at: datetime) -> Run:
    return Run(
        id=uuid.uuid4(),
        model_name=MODEL[0],
        model_version=MODEL[1],
        task=task,
        params=params,
        status="succeeded",
        created_at=created_at,
        started_at=created_at + timedelta(minutes=1),
        finished_at=created_at + timedelta(minutes=6),
    )


def _input(run: Run, n: int, sequence: SequenceRow) -> RunInput:
    """Input item `n` of `run`, given `sequence` (its id must already be set)."""
    return RunInput(id=uuid.uuid4(), run_id=run.id, item=str(n),
                    parts=[RunInputPart(input_type=kinds.SEQUENCE, ref_id=sequence.id)])
