"""`OverlayStorage`: writes to a scratch backend, reads through to the real one."""

import pytest

from protops_storage import OverlayStorage, StorageObjectNotFoundError
from protops_storage.local import LocalStorage


def test_writes_land_in_the_scratch_and_reads_fall_through_to_the_base(tmp_path):
    """A `storage_uri` is a key resolved against its own root, so `run prep`'s scratch
    storage has to read through to the real store — otherwise a catalogued STR-n is unreadable."""
    catalog = LocalStorage(str(tmp_path / "catalog"))
    catalog.put("structures/STR-7.pdb", b"HEADER catalogued", "chemical/x-pdb")
    scratch_root = tmp_path / "scratch"
    storage = OverlayStorage(LocalStorage(str(scratch_root)), catalog)

    assert storage.get("structures/STR-7.pdb") == b"HEADER catalogued"  # falls through to the catalog
    storage.put("structures/STR-8.pdb", b"HEADER imported", "chemical/x-pdb")
    assert storage.get("structures/STR-8.pdb") == b"HEADER imported"  # its own import wins
    assert (scratch_root / "structures/STR-8.pdb").exists()
    assert not (tmp_path / "catalog" / "structures/STR-8.pdb").exists()  # nothing kept in the catalog

    with pytest.raises(StorageObjectNotFoundError):
        storage.get("structures/STR-9.pdb")
