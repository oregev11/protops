"""`POST /api/v1/runs/prep`: what bleaching would do to these inputs for this model, and nothing kept.

The same preview `protops run prep` ran against the database itself, now on the API's. The CLI sent the input files and the
model's `/metadata`; the inputs are resolved inside a transaction that is always rolled back, with file imports going to a
throwaway storage, so no sequence, structure or file survives.
"""
import tempfile

from types import SimpleNamespace

from sqlalchemy.orm import Session

from protops_job_maker import preview
from protops_job_maker.sources import resolve_sequences, resolve_structures
from protops_prep import outcome as prep_outcome
from protops_service.submitting import file_reader
from protops_storage import StorageBackend
from protops_storage.local import LocalStorage
from protops_storage.overlay import OverlayStorage
from protops_wire.dto import PrepReq


def prep_text(session: Session, storage: StorageBackend, req: PrepReq) -> str:
    """Raises `SubmitError` / `InputError` (both `ValueError`): no input, no model, or a recipe setting that is wrong.

    Example:
        >>> print(prep_text(session, storage, PrepReq(model="mock-model", metadata=meta, sequences="seq:MKT")))
        recipe: none
          nothing to change
        1 of 1 input would be sent
    """
    read = file_reader(req.files)
    given = SimpleNamespace(client_factory=lambda _: SimpleNamespace(metadata=lambda: req.metadata))
    with tempfile.TemporaryDirectory(prefix="protops-prep-") as scratch:
        overlay = OverlayStorage(LocalStorage(scratch), storage)   # imports land here, reads see the catalog
        savepoint = session.begin_nested()
        try:
            sequence_ids = resolve_sequences(session, overlay, req.sequences, read) if req.sequences else []
            structure_ids = resolve_structures(session, overlay, req.structures, read) if req.structures else []
            result = preview(session, overlay, model=req.model, model_endpoint=req.model_endpoint, sequence_ids=sequence_ids,
                             structure_ids=structure_ids, prep_overrides=req.prep, metadata_reader=lambda _: req.metadata,
                             compute_factory=lambda _: given)
        finally:
            savepoint.rollback()
    return prep_outcome.preview_text(result.prep, len(result.items))
