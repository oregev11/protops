"""Turn a run-input slot's value into catalog ids.

The only place in the job maker that reads user input. `submit()` receives the
id lists this returns, and knows nothing about files, handles or user text.

Each slot takes exactly ONE value:

| Slot       | One item                               | Many items                   |
|------------|----------------------------------------|------------------------------|
| sequences  | `SEQ-142` · uuid · `seq:MKTAYIAK`      | `x.fasta` · `ids.txt` · `RUN-7` |
| structures | `STR-31` · uuid · `target.pdb`         | `ids.txt` · `RUN-7`          |

Content values (`seq:`, FASTA, PDB) are imported into the catalog first. Nothing
here commits (rows are flushed so ids exist); the job maker commits them with the
RUN row. No web fetch: a value is a catalog id, a local file, or inline residues.

Example:
    >>> resolve_sequences(session, storage, "variants.fasta")
    [UUID('…'), UUID('…')]
    >>> resolve_structures(session, storage, "STR-31")
    [UUID('…')]
"""

import re
import uuid
from collections.abc import Callable
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from protops_catalog.formats import InvalidFileError, get_format
from protops_catalog.importing import import_structure
from protops_db.handles import KIND_NAMES, HandleError, get_by_handle, is_handle, parse_handle
from protops_db.models import Run, SequenceRow, Structure
from protops_job_maker.inputs import InputError
from protops_storage import StorageBackend

FASTA_SUFFIXES = (".fasta", ".fa", ".faa")
PDB_SUFFIXES = (".pdb", ".ent")
INLINE_PREFIX = "seq:"

_RESIDUES = re.compile(r"^[A-Za-z]+$")


def resolve_sequences(session: Session, storage: StorageBackend, value: str, read: Callable[[str], str] = None) -> list[uuid.UUID]:
    """SEQUENCE ids for a `--sequences` value: `SEQ-n` · uuid · `seq:<residues>` · FASTA · ids.txt · `RUN-n`.
    `read` turns a file value into its text (default: the local file; the API passes the text the CLI sent)."""
    read = read or _read
    value = value.strip()
    if value.startswith(INLINE_PREFIX):
        return [_import_residues(session, value[len(INLINE_PREFIX):])]
    if _is_suffix(value, FASTA_SUFFIXES):
        return _import_fasta(session, read(value))
    if _is_suffix(value, PDB_SUFFIXES):
        raise InputError(f"{value}: a PDB file goes in --structures, not --sequences")
    return _resolve_ids(session, value, "SEQ", read, accepted="SEQ-<n>, a sequence uuid, seq:<residues>, "
                                                               "a .fasta file, an ids .txt file or RUN-<n>")


def resolve_structures(session: Session, storage: StorageBackend, value: str, read: Callable[[str], str] = None) -> list[uuid.UUID]:
    """STRUCTURE ids for a `--structures` value: `STR-n` · uuid · PDB file · ids.txt · `RUN-n`."""
    read = read or _read
    value = value.strip()
    if value.startswith(INLINE_PREFIX) or _is_suffix(value, FASTA_SUFFIXES):
        raise InputError(f"{value}: sequences go in --sequences, not --structures")
    if _is_suffix(value, PDB_SUFFIXES):
        return [_import_pdb(session, storage, read(value))]
    return _resolve_ids(session, value, "STR", read, accepted="STR-<n>, a structure uuid, a .pdb file, "
                                                               "an ids .txt file or RUN-<n>")


def _resolve_ids(session: Session, value: str, kind: str, read: Callable[[str], str], accepted: str) -> list[uuid.UUID]:
    """The id-shaped values both slots share: `RUN-n`, a handle, a uuid, or an ids `.txt` file."""
    if is_handle(value) and parse_handle(value)[0] == "RUN":
        return _run_outputs(session, value, kind)
    if is_handle(value) or _is_uuid(value):
        return [_lookup(session, value, kind)]
    if _is_suffix(value, (".txt",)):
        return _read_ids_file(session, value, kind, read)
    raise InputError(f"{value!r} is not a recognised input; expected {accepted}")


def _lookup(session: Session, text: str, kind: str) -> uuid.UUID:
    """One catalog id from a handle or uuid, checked to be of the slot's kind."""
    if is_handle(text):
        try:
            return get_by_handle(session, text, expected=kind).id
        except HandleError as exc:
            raise InputError(str(exc)) from exc
    model = SequenceRow if kind == "SEQ" else Structure
    row = session.get(model, uuid.UUID(text))
    if row is None:
        raise InputError(f"{text} is not a cataloged {KIND_NAMES[kind]}")
    return row.id


def _read_ids_file(session: Session, path: str, kind: str, read: Callable[[str], str]) -> list[uuid.UUID]:
    """One handle or uuid per line; blank lines and `#` comments are skipped."""
    lines = [line.strip() for line in read(path).splitlines()]
    ids = [line for line in lines if line and not line.startswith("#")]
    if not ids:
        raise InputError(f"{path}: no ids in file")
    for line in ids:
        if not (is_handle(line) or _is_uuid(line)):
            raise InputError(f"{path}: {line!r} is not a handle or uuid")
        if is_handle(line) and parse_handle(line)[0] == "RUN":
            raise InputError(f"{path}: {line} — a run's outputs are passed as the slot value RUN-<n>, not in a file")
    return [_lookup(session, line, kind) for line in ids]


def _run_outputs(session: Session, handle: str, kind: str) -> list[uuid.UUID]:
    """The sequences (or structures) a run generated, in the order they were stored."""
    run = get_by_handle(session, handle, expected="RUN")
    model = SequenceRow if kind == "SEQ" else Structure
    ids = session.scalars(select(model.id).where(model.run_id == run.id).order_by(model.handle)).all()
    if not ids:
        raise InputError(f"{handle} produced no {KIND_NAMES[kind]}s")
    return list(ids)


def _import_residues(session: Session, residues: str) -> uuid.UUID:
    if not _RESIDUES.match(residues):
        raise InputError(f"seq:{residues!r}: expected residue letters only, e.g. seq:MKTAYIAK")
    row = SequenceRow.new_reference(residues.upper(), source="inline")
    session.add(row)
    session.flush()
    return row.id


def _import_fasta(session: Session, text: str) -> list[uuid.UUID]:
    try:
        rows = [SequenceRow.from_record(record) for record in get_format("fasta").parse(text)]
    except InvalidFileError as exc:
        raise InputError(str(exc)) from exc
    session.add_all(rows)
    session.flush()
    return [row.id for row in rows]


def _import_pdb(session: Session, storage: StorageBackend, text: str) -> uuid.UUID:
    """Stored unlinked: protops never derives a sequence from a structure."""
    try:
        structure, _ = import_structure(session, storage, text)
    except InvalidFileError as exc:
        raise InputError(str(exc)) from exc
    return structure.id


def _read(path: str) -> str:
    try:
        return Path(path).read_text()
    except FileNotFoundError:
        raise InputError(f"{path}: file not found") from None


def file_value(value: str) -> str | None:
    """The path a slot value names, when it is a file (FASTA, PDB, ids .txt); None for ids, handles and `seq:`.
    The CLI reads these on its own machine and sends their text to the API."""
    value = value.strip()
    return value if not value.startswith(INLINE_PREFIX) and _is_suffix(value, FASTA_SUFFIXES + PDB_SUFFIXES + (".txt",)) else None


def read_file(path: str) -> str:
    """The text of a local input file; `InputError` when it is missing."""
    return _read(path)


def _is_suffix(value: str, suffixes: tuple[str, ...]) -> bool:
    return value.lower().endswith(suffixes)


def _is_uuid(text: str) -> bool:
    try:
        uuid.UUID(text)
    except ValueError:
        return False
    return True
