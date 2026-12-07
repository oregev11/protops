"""Build a run's input items from catalog ids.

`submit()` hands over two id lists, as `sources.py` resolved them from the user's
input. Their sizes pick the run's **shape**, checked before any RUN row exists:

| Shape           | Sequences | Structures | Item i gets                          |
|-----------------|-----------|------------|--------------------------------------|
| sequences only  | N         | —          | sequence i                           |
| structures only | —         | M          | structure i                          |
| N × N           | N         | N          | sequence i + structure i (position)  |
| N × 1           | N         | 1          | sequence i + the one structure       |
| none            | —         | —          | nothing (params only)                |

Anything else raises `InputError`. A structure's file is read from protops-storage
and copied into every item that uses it.

With the model's bleaching recipe, every item is cleaned before
it's sent: the catalog rows stay as they are, only the item's copy changes. An item the
recipe can't clean is left out, with its reason recorded. `submit` stores the whole
manifest unbleached (`build_items` with no recipe); each shard's runner bleaches its part when it
starts, with its model's own recipe (`raw_items_from_manifest` supplies the items).

Items are numbered `"1"`..`"n"` in input order: the `item_id` the model echoes back on
its outputs. The same numbering goes into the run's manifest (`RUN_ITEM`), so an
output resolves to its item's sequence and structure, even when one sequence appears
in several items.

Example:
    >>> build_items(session, storage, [seq_a, seq_b], [target])   # N × 1
    RunInputs(items=[SequenceRecord(item_id='1', sequence='MKT…', structure='HEADER…'), …],
              manifest=[InputItem(item_id='1', refs=(('sequence', UUID('…')), ('structure', UUID('…')))), …])
"""

import uuid
from typing import NamedTuple

from sqlalchemy.orm import Session

from protops_core import SequenceRecord
from protops_core.tasks import InputShape
from protops_db import kinds
from protops_db.handles import format_handle
from protops_db.models import SequenceRow, Structure
from protops_db.runs import InputItem
from protops_prep import bleach_one
from protops_storage import StorageBackend
from protops_wire.dto import RawItem, StructureText


class InputError(ValueError):
    pass


class RunInputs(NamedTuple):
    """What a run receives: `items` for the model, the `manifest` to record (one per item
    sent), and `prep`, what bleaching did (stored as `RUN.prep`; None when no recipe ran)."""

    items: list[SequenceRecord]
    manifest: list[InputItem]
    prep: dict | None = None


def build_items(
    session: Session,
    storage: StorageBackend,
    sequence_ids: list[uuid.UUID],
    structure_ids: list[uuid.UUID],
    recipe: list[dict] | None = None,
) -> RunInputs:
    """Load the rows, check the shape, build one numbered item per pair, and bleach each
    with `recipe`: an item the recipe can't clean is left out, with
    its reason in `prep["skipped"]`. Item numbers stay as built, so a skipped item leaves a gap.
    """
    sequences = [_load(session, SequenceRow, i, "sequence") for i in sequence_ids]
    structures = [_load(session, Structure, i, "structure") for i in structure_ids]
    pairs = _pair(sequences, structures)
    contents = {s.id: storage.get(s.storage_uri).decode() for s in structures}
    items, manifest = [], []
    prep = {"recipe": recipe, "notes": {}, "skipped": []} if recipe is not None else None
    for n, (sequence, structure) in enumerate(pairs, start=1):
        item_id = str(n)
        item = _item(item_id, sequence, structure, contents[structure.id] if structure else None)
        if prep is not None:
            item = bleach_one(item, " + ".join(format_handle(row) for row in (sequence, structure) if row), prep)
            if item is None:
                continue  # skipped: its reason is in prep["skipped"]
        items.append(item)
        manifest.append(InputItem(item_id, tuple(_refs(sequence, structure))))
    return RunInputs(items, manifest, prep)


def raw_items_from_manifest(
    session: Session, storage: StorageBackend, manifest: list[InputItem],
) -> tuple[list[RawItem], dict[str, StructureText]]:
    """A shard's part of a run's manifest as the runner receives it: raw items (not bleached yet: that needs
    the model's own recipe, which only the runner can read) and each distinct structure file once. (
    bleaching runs on the runner when a shard starts)

    Example:
        >>> items, structures = raw_items_from_manifest(session, storage, shard_manifest)
        >>> items[0].label, list(structures)
        ('SEQ-9 + STR-3', ['STR-3'])
    """
    items, structures = [], {}
    for entry in manifest:
        sequence_id, structure_id = entry.one(kinds.SEQUENCE), entry.one(kinds.STRUCTURE)
        sequence = _load(session, SequenceRow, sequence_id, "sequence") if sequence_id else None
        structure = _load(session, Structure, structure_id, "structure") if structure_id else None
        ref = format_handle(structure) if structure else None
        if structure and ref not in structures:
            structures[ref] = StructureText(text=storage.get(structure.storage_uri).decode(), format=structure.format)
        items.append(RawItem(
            item_id=entry.item_id, label=" + ".join(format_handle(row) for row in (sequence, structure) if row),
            sequence=sequence.sequence if sequence else None, structure_ref=ref,
            structure_format=structure.format if structure else None))
    return items, structures


def _refs(sequence: SequenceRow | None, structure: Structure | None) -> list[tuple[str, uuid.UUID]]:
    """What this item was given, as `(kind, ref_id)` pairs for the manifest (`protops_db.kinds`).
    A new input kind appends another pair here; nothing else changes."""
    given = ((kinds.SEQUENCE, sequence), (kinds.STRUCTURE, structure))
    return [(kind, row.id) for kind, row in given if row is not None]


def input_shape(n_sequences: int, n_structures: int) -> InputShape:
    """The run's input shape from its counts; raises `InputError` for
    an unpairable mix. A task accepts only some shapes (`protops_core.tasks`).

    Example:
        >>> input_shape(3, 1), input_shape(0, 2), input_shape(0, 0)
        ('n_by_1', 'structures', 'none')
    """
    n, m = n_sequences, n_structures
    if n == 0 and m == 0:
        return "none"
    if m == 0:
        return "sequences"
    if n == 0:
        return "structures"
    if n == m:
        return "n_by_n"
    if m == 1:
        return "n_by_1"
    raise InputError(
        f"{n} sequences × {m} structures: give equal counts (paired by position) or a single structure"
    )


def _pair(
    sequences: list[SequenceRow], structures: list[Structure]
) -> list[tuple[SequenceRow | None, Structure | None]]:
    """Which sequence goes with which structure in each item, by the run's shape."""
    shape = input_shape(len(sequences), len(structures))
    if shape in ("none", "sequences"):
        return [(sequence, None) for sequence in sequences]
    if shape == "structures":
        return [(None, structure) for structure in structures]
    if shape == "n_by_n":
        return list(zip(sequences, structures))
    return [(sequence, structures[0]) for sequence in sequences]  # n_by_1


def _load(session: Session, model: type, row_id: uuid.UUID, kind: str) -> SequenceRow | Structure:
    row = session.get(model, row_id)
    if row is None:
        raise InputError(f"{row_id} is not a cataloged {kind}")
    return row


def _item(item_id: str, sequence: SequenceRow | None, structure: Structure | None, content: str | None) -> SequenceRecord:
    return SequenceRecord(
        item_id=item_id,
        sequence=sequence.sequence if sequence else None,
        structure=content,
        structure_format=structure.format if structure else None,
    )
