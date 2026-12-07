"""Human-readable handles: `SEQ-142`, `STR-31`, `RUN-7`, `SHD-9`, `RNR-3`, `HST-2`.

Every SEQUENCE / STRUCTURE / RUN / RUN_SHARD / RUNNER / COMPUTE_HOST row has an integer `handle` column; this module is
the one place that turns it into text and back. The uuid `id` stays the primary key.

Example:
    >>> parse_handle("seq-142")
    ('SEQ', 142)
    >>> format_handle(session.get(Run, run_id))
    'RUN-7'
    >>> get_by_handle(session, "STR-31", expected="STR").storage_uri
    'file:///…/structures/STR-31.pdb'
"""

import re

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from protops_db.models import ComputeHost, Run, RunShard, Runner, SequenceRow, Structure

MODELS = {"SEQ": SequenceRow, "STR": Structure, "RUN": Run, "SHD": RunShard, "RNR": Runner, "HST": ComputeHost}
KIND_NAMES = {"SEQ": "sequence", "STR": "structure", "RUN": "run", "SHD": "shard", "RNR": "runner",
              "HST": "compute host"}
Handled = SequenceRow | Structure | Run | RunShard | Runner | ComputeHost

_HANDLE = re.compile(rf"^({'|'.join(MODELS)})-([1-9][0-9]*)$", re.IGNORECASE)


class HandleError(LookupError):
    pass


def is_handle(text: str) -> bool:
    """True if `text` looks like a handle (it may still not exist in the DB)."""
    return _HANDLE.match(text.strip()) is not None


def parse_handle(text: str) -> tuple[str, int]:
    """`"SEQ-142"` → `("SEQ", 142)`. Case-insensitive; raises `HandleError` on anything else."""
    match = _HANDLE.match(text.strip())
    if match is None:
        raise HandleError(f"{text!r} is not a handle (expected {', '.join(p + '-<n>' for p in MODELS)})")
    return match.group(1).upper(), int(match.group(2))


def format_handle(row: Handled) -> str:
    """The row's handle as text, e.g. `STR-31`. The row must be flushed (handle assigned)."""
    prefix = next(prefix for prefix, model in MODELS.items() if isinstance(row, model))
    return f"{prefix}-{row.handle}"


def reserve_handle(session: Session, model: type[Handled]) -> int:
    """Take the next handle for `model` before its row is inserted — for when the handle
    is needed up front (e.g. a structure's storage key is `structures/STR-<n>.pdb`).
    Set it on the row explicitly; the DB then keeps its own numbering past it."""
    sequence = func.pg_get_serial_sequence(model.__tablename__, "handle")
    return session.scalar(select(func.nextval(sequence)))


def get_by_handle(session: Session, text: str, expected: str | None = None) -> Handled:
    """Look a row up by handle. With `expected` (`"SEQ"`, `"RUN"`, …), a handle of another
    kind is rejected with a clear message instead of a "not found"."""
    kind, number = parse_handle(text)
    if expected is not None and kind != expected:
        raise HandleError(f"{kind}-{number} is a {KIND_NAMES[kind]}, not a {KIND_NAMES[expected]}")
    model = MODELS[kind]
    row = session.scalars(select(model).where(model.handle == number)).one_or_none()
    if row is None:
        raise HandleError(f"no {KIND_NAMES[kind]} {kind}-{number}")
    return row
