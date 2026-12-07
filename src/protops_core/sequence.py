"""In-memory sequence data model (protops-core).

Plain, frozen dataclasses — no SQLAlchemy, no FastAPI — for holding
sequences in memory wherever they move through the pipeline without a
DB session: CLI-parsed FASTA/PDB input, the model container's
`/run`/`/results` HTTP bodies, the orchestrator's per-poll buffer.
`SequenceRecord` is deliberately the same shape as the model container's
item JSON — that JSON *is* a serialized `SequenceRecord`, not a
second, separately-maintained shape. `protops_db.models.SequenceRow` owns
the conversion to/from the ORM at its boundary
(`to_record()`/`from_record()`).
"""

from dataclasses import dataclass, field


# The 20 standard amino acids: the default alphabet a model reads.
STANDARD_AMINO_ACIDS = "ACDEFGHIKLMNPQRSTVWY"

@dataclass(frozen=True, slots=True)
class ScoreValue:
    metric: str
    value: float


@dataclass(frozen=True, slots=True)
class SequenceRecord:
    item_id: str | None
    sequence: str | None = None
    structure: str | None = None
    structure_format: str | None = None
    scores: list[ScoreValue] = field(default_factory=list)
    status: str = "ok"
    error: str | None = None
    source: str | None = None
    organism: str | None = None
    annotations: dict | None = None
    # Generate output only: the input item this sequence was derived from
    # (becomes SequenceRow.parent_id). Null on inputs and scores.
    parent_id: str | None = None


@dataclass(frozen=True, slots=True)
class SequenceBatch:
    items: list[SequenceRecord]
    params: dict = field(default_factory=dict)
