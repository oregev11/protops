"""Turn one `/results` page into protops-db / protops-storage writes.

Called once per poll inside the orchestrator's single per-poll
transaction: rows are added, then flushed together — one INSERT per table
per poll, never one per item.

An output's `item_id` / `parent_id` is a key of the run's input manifest (`run_inputs.item`), not a catalog id. Every
row written here is stamped
with that item's `run_inputs` row (`input_item_id`, shown as `IPT-n`), so what
an output was made from is the item's `run_input_parts` — a parent sequence, a
backbone, or whatever kind a later model takes:

- `item_id` set (a **score** output): each score becomes a SCORE with the
  item's sequence and structure (either may be null, never both).
- `item_id` null (a **generate** output): a net-new sequence belonging to
  `parent_id`'s item. Inverse folding, whose item holds only a backbone, now
  records that backbone like any other input — it used to be lost.
- `structure` payload: stored in protops-storage, plus a STRUCTURE row linked
  to the output's sequence (the model generated it *for* that sequence). Scores
  in the same output are recorded against that new structure.
- `status: error` items, and keys that aren't one of the run's input items,
  are skipped and reported back to the caller.

A model may return any number of outputs per input item.
"""

import uuid
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from protops_catalog.store import put_structure
from protops_core import SequenceRecord
from protops_db import kinds
from protops_db.models import Score, SequenceRow
from protops_db.runs import InputItem, get_run_inputs
from protops_storage import StorageBackend


@dataclass
class PageWrite:
    written: int = 0  # rows added, for the caller's progress line
    stored_uris: list[str] = field(default_factory=list)  # to clean up if the commit fails
    problems: list[str] = field(default_factory=list)  # one line per skipped item, for the run log


def write_page(session: Session, storage: StorageBackend, run_id: uuid.UUID, items: list[SequenceRecord]) -> PageWrite:
    """Add the rows for one `/results` page (flushed, not committed) and report what was written.

    Example:
        >>> write_page(session, storage, run.id, page.items).written
        2
    """
    page = _Page(session, storage, run_id, get_run_inputs(session, run_id), PageWrite())
    for item in items:
        if item.status == "error":
            page.out.problems.append(f"item {item.item_id or item.parent_id}: model error: {item.error}")
        elif item.item_id is not None:
            page.answer(item)
        else:
            page.new_sequence(item)
    session.flush()
    return page.out


@dataclass
class _Page:
    """One page's write context: where rows go, the run's input manifest, and the running report."""

    session: Session
    storage: StorageBackend
    run_id: uuid.UUID
    manifest: dict[str, InputItem]
    out: PageWrite

    def answer(self, item: SequenceRecord) -> None:
        """An output about an input item (`item_id` set): scores of it, and/or a structure for its sequence."""
        run_item = self._input_item(item.item_id, "item_id")
        if run_item is not None:
            self.payload(item, self._sequence_of(run_item),
                         input_item_id=run_item.id, structure_id=run_item.one(kinds.STRUCTURE))

    def new_sequence(self, item: SequenceRecord) -> None:
        """A generated sequence (`item_id` null): a net-new row belonging to `parent_id`'s item,
        whatever that item holds — a parent sequence, a backbone, or both."""
        if not item.sequence:
            self.out.problems.append("net-new item has no sequence; skipped")
            return
        input_item_id = None
        if item.parent_id:
            run_item = self._input_item(item.parent_id, "parent_id")
            if run_item is None:
                return
            input_item_id = run_item.id
        row = SequenceRow.new_derived(item.sequence, run_id=self.run_id, input_item_id=input_item_id)
        row.id = uuid.uuid4()  # set now, not at flush: the structure below links to it
        self.session.add(row)
        self.out.written += 1
        self.payload(item, row, input_item_id=input_item_id, structure_id=None)

    def payload(self, item: SequenceRecord, sequence: SequenceRow | None, *,
                input_item_id: uuid.UUID | None, structure_id: uuid.UUID | None) -> None:
        """The output's structure file (for `sequence`) and its scores (of `sequence`, against
        `structure_id`, or against the new structure when the output carries one). Everything
        written is stamped with `input_item_id`: the run input item (`IPT-n`) it came out of."""
        if item.structure:
            structure = put_structure(self.session, self.storage, sequence, item.structure,
                                      item.structure_format or "pdb", run_id=self.run_id,
                                      input_item_id=input_item_id)
            self.out.stored_uris.append(structure.storage_uri)
            self.out.written += 1
            structure_id = structure.id
        for score in item.scores:
            row = Score(id=uuid.uuid4(), run_id=self.run_id, input_item_id=input_item_id, sequence=sequence,
                        structure_id=structure_id, metric=score.metric, value=score.value)
            self.session.add(row)
            self.out.written += 1

    def _input_item(self, key: str, id_name: str) -> InputItem | None:
        """The run's input item `key`, or None with a problem line when the run has no such item."""
        run_item = self.manifest.get(key)
        if run_item is None:
            self.out.problems.append(f"{id_name} {key} is not one of this run's input items; skipped")
        return run_item

    def _sequence_of(self, run_item: InputItem) -> SequenceRow | None:
        ref_id = run_item.one(kinds.SEQUENCE)
        return self.session.get(SequenceRow, ref_id) if ref_id else None
