"""Input kinds a run can consume.

A run's manifest (`run_input_parts`) records what each item was given as `(kind, ref_id)` pairs
rather than one nullable FK column per kind. `kind` is a registered name, `ref_id` the row
it names in that kind's own table — the repo's design idiom, already used by
`protops_catalog.sources`, the import/export formats and `ModelAdapter`: one fixed
interface, dispatched by name, so a new kind never changes `run_input_parts` or its callers.

Adding one (an MSA, an embedding set, a template) is a table plus a `register_kind` call;
no migration on `run_input_parts`, no change to the model contract.

The cost of dispatching by name is that `ref_id` has **no database foreign key** — nothing
stops a dangling ref, and deletes don't cascade. That is the deliberate trade for an open
set of kinds; `resolve()` is the one place that turns a pair back into a row, so a dangling
ref surfaces there as `None` rather than silently.

Example:
    >>> kind_names()
    ['sequence', 'structure']
    >>> hids(session, [(SEQUENCE, seq.id), (STRUCTURE, target.id)])
    {UUID('…'): 'SEQ-7', UUID('…'): 'STR-3'}
"""

import uuid
from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from protops_db.models import SequenceRow, Structure

SEQUENCE = "sequence"
STRUCTURE = "structure"


class UnknownKindError(LookupError):
    """No input kind is registered under that name."""


_KINDS: dict[str, type] = {}


def register_kind(name: str, model: type) -> None:
    """Register `name` as an input kind stored in `model`'s table."""
    _KINDS[name] = model


def kind_names() -> list[str]:
    """Every registered kind name, sorted — what a manifest's `kind` column may hold."""
    return sorted(_KINDS)


def table_for(kind: str) -> type:
    """The model class holding rows of `kind`; raises `UnknownKindError` for an unknown one."""
    try:
        return _KINDS[kind]
    except KeyError:
        raise UnknownKindError(f"unknown input kind {kind!r}; registered: {', '.join(kind_names())}") from None


def resolve(session: Session, kind: str, ref_id: uuid.UUID):
    """The row `(kind, ref_id)` names, or None when it no longer exists (no FK enforces it)."""
    return session.get(table_for(kind), ref_id)


def hids(session: Session, refs: Iterable[tuple[str, uuid.UUID]]) -> dict[uuid.UUID, str]:
    """`{ref_id: hid}` for `(kind, ref_id)` pairs — one query per kind, for showing a
    manifest as human ids (`SEQ-7`, `STR-3`) instead of uuids."""
    by_kind: dict[str, set[uuid.UUID]] = {}
    for kind, ref_id in refs:
        by_kind.setdefault(kind, set()).add(ref_id)
    found: dict[uuid.UUID, str] = {}
    for kind, ids in by_kind.items():
        model = table_for(kind)
        found.update({row.id: row.hid for row in session.scalars(select(model).where(model.id.in_(ids)))})
    return found


register_kind(SEQUENCE, SequenceRow)
register_kind(STRUCTURE, Structure)
