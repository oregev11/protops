"""`put_structure`: files are stored under the structure's STR-n handle."""

import pytest

from protops_catalog.store import put_structure, structure_key
from protops_db.handles import format_handle
from protops_storage.local import LocalStorage


def test_structure_key_names_the_file_by_handle():
    assert structure_key(31, "pdb") == "structures/STR-31.pdb"


@pytest.mark.integration
def test_put_structure_stores_the_file_under_its_handle(db_session, tmp_path, pdb_1crn):
    storage = LocalStorage(str(tmp_path))

    structure = put_structure(db_session, storage, None, pdb_1crn, "pdb")
    db_session.flush()

    assert structure.storage_uri.endswith(f"structures/{format_handle(structure)}.pdb")
    assert storage.get(structure.storage_uri).decode() == pdb_1crn


@pytest.mark.integration
def test_put_structure_knows_its_id_before_the_flush(db_session, tmp_path, pdb_1crn):
    """The orchestrator records a new structure's id in RUN.output_refs before flushing its page."""
    structure = put_structure(db_session, LocalStorage(str(tmp_path)), None, pdb_1crn, "pdb")
    assert structure.id is not None
