"""Writing structures into the catalog: file into protops-storage, row into
protops-db. Shared by the catalog API's structure import, the
protops-job-maker's file inputs, and the orchestrator's structure outputs.

A structure is linked to a sequence only when the caller has one: the user
paired them, or a model generated the structure for it. protops never
derives a sequence from a structure's chains.

Nothing here commits; the caller owns the transaction (and deletes the
stored file if its commit fails).
"""

import uuid

from sqlalchemy.orm import Session

from protops_catalog.formats.pdb import parse_pdb
from protops_db.handles import reserve_handle
from protops_db.models import SequenceRow, Structure
from protops_storage import StorageBackend

STRUCTURE_CONTENT_TYPES = {"pdb": "chemical/x-pdb", "cif": "chemical/x-mmcif"}
STRUCTURE_PARSERS = {"pdb": parse_pdb}


def structure_key(handle: int, fmt: str) -> str:
    """Storage key for a structure file, named by its handle: `structure_key(31, "pdb")` → `structures/STR-31.pdb`."""
    return f"structures/STR-{handle}.{fmt}"


def put_structure(
    session: Session,
    storage: StorageBackend,
    sequence: SequenceRow | None,
    content: str,
    fmt: str,
    *,
    run_id: uuid.UUID | None = None,
    input_item_id: uuid.UUID | None = None,
) -> Structure:
    """Store `content` under `structures/STR-<n>.<fmt>` and add its STRUCTURE row, linked
    to `sequence` when one is given.

    `run_id`/`input_item_id` say which run input item (`IPT-n`) produced it; both are null
    for an import.

    Example:
        >>> put_structure(session, storage, None, pdb_text, "pdb").storage_uri
        'file:///…/structures/STR-31.pdb'
    """
    handle = reserve_handle(session, Structure)
    storage_uri = storage.put(
        structure_key(handle, fmt),
        content.encode(),
        STRUCTURE_CONTENT_TYPES.get(fmt, "application/octet-stream"),
    )
    # id set now, not at flush: callers link to it before the page is flushed
    structure = Structure(id=uuid.uuid4(), handle=handle, sequence=sequence, storage_uri=storage_uri, format=fmt,
                          run_id=run_id, input_item_id=input_item_id)
    session.add(structure)
    return structure

