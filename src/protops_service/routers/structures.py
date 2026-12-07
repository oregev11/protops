"""A run's structure files through the API: the web page and `protops structures get` use these.

    GET /api/v1/structures?run=RUN-5&ids=STR-12,STR-13   the structures of a run and/or by id (union)  -> {structures, missing}
    GET /api/v1/structures/STR-12                        the file itself, as it was stored (.pdb / .cif)

Handles, not uuids, and never a storage key or uri: the API is the only storage client.
"""

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from protops_catalog.api import get_session, get_storage_backend, structure_download
from protops_db.handles import HandleError, get_by_handle
from protops_db.models import Structure
from protops_service.routers.runs import find_run, not_a_run_token
from protops_storage import StorageBackend
from protops_wire.dto import StructureRow, StructuresReply

router = APIRouter(prefix="/api/v1/structures", dependencies=[Depends(not_a_run_token)])


def row_of(structure: Structure) -> StructureRow:
    return StructureRow(hid=structure.hid, format=structure.format,
                        run=structure.run.hid if structure.run else None,
                        sequence=structure.sequence.hid if structure.sequence else None)


@router.get("", response_model=StructuresReply)
def list_structures(run: str | None = None, ids: str | None = Query(None, description="comma-separated STR-n"),
                    session: Session = Depends(get_session)):
    """The structures of `run` and/or the ones named in `ids`, each once, by handle. Ids that match no structure are
    listed in `missing`. 422 when neither is given: this never lists every structure in the database."""
    wanted = [text.strip() for text in (ids or "").split(",") if text.strip()]
    if not run and not wanted:
        raise HTTPException(status_code=422, detail="say which: run=RUN-n and/or ids=STR-n,STR-m")
    found: dict[str, Structure] = {}
    if run:
        for structure in session.scalars(select(Structure).where(Structure.run_id == find_run(session, run).id)):
            found[structure.hid] = structure
    missing = []
    for text in wanted:
        try:
            structure = get_by_handle(session, text, expected="STR")
        except HandleError:
            missing.append(text)
        else:
            found[structure.hid] = structure
    return StructuresReply(structures=[row_of(s) for s in sorted(found.values(), key=lambda s: s.handle)], missing=missing)


@router.get("/{hid}")
def get_structure_file(hid: str, session: Session = Depends(get_session), storage: StorageBackend = Depends(get_storage_backend)):
    """The structure file as stored, named `STR-n.<format>`. 404 for an unknown id, a handle of another kind, or a file gone from storage."""
    try:
        structure = get_by_handle(session, hid, expected="STR")
    except HandleError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from None
    return structure_download(structure, storage, f"{structure.hid}.{structure.format}")
