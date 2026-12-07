"""Importing files into the catalog: one path per kind, shared by the API upload, the CLI
(`protops sequences import` / `structures import`) and the UI's Import page.

- `format_for(filename)` picks the format from the file's suffix, so callers don't have to ask.
- `import_sequences(session, text, fmt)` parses the file and adds one reference SEQUENCE row per
  record (GenBank keeps its organism and feature table in `annotations`).

protops stores protein sequences, so a nucleotide GenBank record (`molecule_type` DNA/RNA, e.g. an
NCBI *nucleotide* entry) is refused rather than stored as residues; download the protein record
(GenPept) instead. A FASTA file can't say what it holds, so it isn't checked. Nothing here
commits: rows are flushed (their `SEQ-n` handles exist) and the caller owns the transaction.

Example:
    >>> format_for("NP_000508.gp"), format_for("variants.fa")
    ('genbank', 'fasta')

    and, with a DB session, `import_sequences(session, Path("NP_000508.gp").read_text(), "genbank")`
    returns one row whose `organism` is 'Homo sapiens' and whose `annotations["features"]` holds
    the record's feature table.
"""

from pathlib import PurePath

from sqlalchemy.orm import Session

from protops_catalog.formats import InvalidFileError, get_format
from protops_catalog.store import STRUCTURE_PARSERS, put_structure
from protops_catalog.structure import StructureRecord
from protops_db.models import SequenceRow, Structure
from protops_storage import StorageBackend

SUFFIX_FORMATS = {
    ".fasta": "fasta", ".fa": "fasta", ".faa": "fasta",
    ".gb": "genbank", ".gbk": "genbank", ".gp": "genbank", ".gpff": "genbank", ".genbank": "genbank",
    ".csv": "csv",
}


def format_for(filename: str) -> str:
    """The sequence format a file's suffix names; raises `ValueError` for an unknown suffix."""
    suffix = PurePath(filename).suffix.lower()
    try:
        return SUFFIX_FORMATS[suffix]
    except KeyError:
        known = ", ".join(sorted(SUFFIX_FORMATS))
        raise ValueError(f"{filename}: can't tell the format from {suffix or 'no suffix'!r} "
                         f"(known: {known}); pass the format explicitly") from None


def import_sequences(session: Session, text: str, fmt: str) -> list[SequenceRow]:
    """Parse `text` as `fmt` and add one reference row per record; raises `InvalidFileError`
    (nothing added) for an unparsable file or a nucleotide GenBank record."""
    records = get_format(fmt).parse(text)
    for record in records:
        molecule = (record.annotations or {}).get("molecule_type")
        if molecule and molecule.lower() != "protein":
            name = (record.annotations or {}).get("id", "a record")
            raise InvalidFileError(f"{name} is a {molecule} record; protops stores protein sequences "
                                   "(download the protein / GenPept record instead)")
    rows = [SequenceRow.from_record(record) for record in records]
    session.add_all(rows)
    session.flush()
    return rows


def import_structure(
    session: Session, storage: StorageBackend, text: str, fmt: str = "pdb",
) -> tuple[Structure, StructureRecord]:
    """Parse `text` as a structure file, store it, and add its row; returns both the row and the
    parsed record (its metadata and chains, which callers print or return).

    The structure is stored on its own, never linked to a sequence: which sequence goes with a
    structure is the user's call (review).

    Raises `InvalidFileError` for an unknown format or an unparsable file, having stored nothing.
    Nothing here commits — but the file is written before the caller's commit, so a caller whose
    commit fails must `storage.delete(structure.storage_uri)`; `commit_or_discard()` does that.
    """
    if fmt not in STRUCTURE_PARSERS:
        raise InvalidFileError(f"unknown structure format {fmt!r}; known: {', '.join(sorted(STRUCTURE_PARSERS))}")
    try:
        record = STRUCTURE_PARSERS[fmt](text)
    except ValueError as exc:  # InvalidPdbError and friends
        raise InvalidFileError(str(exc)) from exc
    structure = put_structure(session, storage, None, record.content, record.format)
    session.flush()
    return structure, record


def commit_or_discard(session: Session, storage: StorageBackend, structure: Structure) -> None:
    """Commit, or delete the stored file so a failed commit leaves no orphan behind."""
    try:
        session.commit()
    except Exception:
        storage.delete(structure.storage_uri)
        raise
