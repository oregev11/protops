"""`protops run result`: a run's outputs in the
catalog's export formats.

A run's results are every sequence it generated plus everything it scored, each
with *this run's* scores only. One result row per (sequence, structure) pair: a
score records what was scored and against which structure, so one
sequence scored against two structures is two rows, and a score of a structure
alone is a row with no sequence.
"""

import json
import uuid
from collections import defaultdict
from dataclasses import asdict, dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from protops_catalog.formats import get_format
from protops_catalog.formats.delimited import write_delimited
from protops_core import ScoreValue, SequenceRecord
from protops_db import kinds
from protops_db.handles import format_handle
from protops_db.models import Run, Score, SequenceRow, Structure
from protops_db.runs import get_run_inputs

FORMATS = ("fasta", "csv", "json")


@dataclass
class ResultRecord:
    """One row of a run's results: a sequence and/or a structure (its `STR-n`), with this run's scores."""

    item_id: str | None  # the sequence's id; None for a structure-only row
    sequence: str | None
    parents: list[str] = field(default_factory=list)  # hids of everything its run item was given
    structure: str | None = None
    scores: list[ScoreValue] = field(default_factory=list)


def run_result_records(session: Session, run: Run) -> list[ResultRecord]:
    """Every sequence `run` generated or scored, and every structure it scored alone,
    one row per (sequence, structure) pair, each carrying only this run's scores.

    Order: generated sequences, then scored catalog sequences, then structure-only rows.

    Example:
        >>> [(r.sequence, r.structure) for r in run_result_records(session, n_by_1_run)]
        [('MKT', 'STR-3'), ('MKT', 'STR-4')]
    """
    parents = _parents(session, run)
    scores: dict[tuple, list[ScoreValue]] = defaultdict(list)
    for score in session.scalars(select(Score).where(Score.run_id == run.id).order_by(Score.metric)):
        scores[(score.sequence_id, score.structure_id)].append(ScoreValue(score.metric, score.value))
    structures = _structures(session, {structure for _, structure in scores})

    def by_handle(structure_id: uuid.UUID | None) -> int:  # STR-9 before STR-10; no structure first
        return structures[structure_id].handle if structure_id else 0

    generated = session.scalars(
        select(SequenceRow).where(SequenceRow.run_id == run.id).order_by(SequenceRow.handle)
    ).all()
    scored = session.scalars(
        select(SequenceRow)
        .where(SequenceRow.id.in_({seq for seq, _ in scores if seq}), SequenceRow.run_id.is_distinct_from(run.id))
        .order_by(SequenceRow.handle)
    ).all()

    records = []
    for row in [*generated, *scored]:
        # Only rows this run generated show parents: a scored catalog sequence came from elsewhere.
        made_here = row.run_id == run.id and row.input_item_id is not None
        pairs = sorted((s for seq, s in scores if seq == row.id), key=by_handle)
        for structure_id in pairs or [None]:  # a generated sequence without scores still gets its row
            records.append(ResultRecord(
                item_id=str(row.id),
                sequence=row.sequence,
                parents=parents.get(row.input_item_id, []) if made_here else [],
                structure=format_handle(structures[structure_id]) if structure_id else None,
                scores=scores.get((row.id, structure_id), []),
            ))
    for structure_id in sorted((s for seq, s in scores if seq is None), key=by_handle):
        records.append(ResultRecord(item_id=None, sequence=None, structure=format_handle(structures[structure_id]),
                                    scores=scores[(None, structure_id)]))
    return records


def _parents(session: Session, run: Run) -> dict[uuid.UUID, list[str]]:
    """`{input_item_id: [hid, …]}` — what each of the run's input items (`IPT-n`) was given,
    as human ids.

    This is what an output was made from: `SEQ-7` for a sequence it was derived from, `STR-1`
    for the backbone it was designed for, and whatever kinds a later model takes.

    Loads the whole manifest, as `run_result_records` already loads every row the run produced:
    `run result` is sized for a run you read, not for the 100K-input runs the schema now allows.
    Paging both is a separate job.
    """
    manifest = get_run_inputs(session, run.id)
    hids = kinds.hids(session, [ref for item in manifest.values() for ref in item.refs])
    return {
        item.id: [hids[ref_id] for _, ref_id in item.refs if ref_id in hids]
        for item in manifest.values()
    }


def _structures(session: Session, ids: set[uuid.UUID | None]) -> dict[uuid.UUID, Structure]:
    return {row.id: row for row in session.scalars(select(Structure).where(Structure.id.in_(ids - {None})))}


def format_results(records: list[ResultRecord], fmt: str) -> str:
    """`records` as `fasta` (header: id, `parents=`, `structure=`, `metric=value`; structure-only
    rows left out, see `count_structure_only`), `csv` (one column per metric) or `json`."""
    if fmt == "json":
        return json.dumps([asdict(r) for r in records], indent=2)
    metrics = sorted({s.metric for r in records for s in r.scores})
    if fmt == "csv":
        rows = [
            [r.item_id, " ".join(r.parents), r.sequence, r.structure,
             *({s.metric: s.value for s in r.scores}.get(m) for m in metrics)]
            for r in records
        ]
        return write_delimited(["id", "parents", "sequence", "structure", *metrics], rows)
    if fmt == "fasta":
        def header(r: ResultRecord) -> dict:
            fields = ([f"parents={','.join(r.parents)}"] if r.parents else []) + (
                [f"structure={r.structure}"] if r.structure else []) + [f"{s.metric}={s.value:g}" for s in r.scores]
            return {"id": r.item_id, "description": " ".join(fields)}
        return get_format("fasta").write(
            [SequenceRecord(item_id=r.item_id, sequence=r.sequence, annotations=header(r))
             for r in records if r.sequence is not None]
        )
    raise ValueError(f"unknown format {fmt!r}; expected one of {FORMATS}")


def count_structure_only(records: list[ResultRecord]) -> int:
    """How many rows have no sequence: FASTA can't show them."""
    return sum(r.sequence is None for r in records)
