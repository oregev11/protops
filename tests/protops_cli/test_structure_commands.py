"""`protops structures import` and `export`: a PDB file into the catalog, and a stored one back out."""

import io
from pathlib import Path

import pytest

from protops_cli.main import Context, main
from protops_db.handles import get_by_handle
from protops_storage.local import LocalStorage

CRAMBIN = Path(__file__).parents[1] / "protops_catalog" / "fixtures" / "pdb_1CRN.pdb"


def cli(argv, session=None, storage=None):
    out = io.StringIO()
    code = main(argv, Context(out=out, make_session=lambda: session, make_storage=lambda: storage))
    return code, out.getvalue()


@pytest.mark.integration
def test_pdb_file_is_stored_and_listed_by_chain(db_session, tmp_path):
    storage = LocalStorage(str(tmp_path))

    code, out = cli(["structures", "import", str(CRAMBIN)], db_session, storage)

    assert code == 0, out
    header, chain = out.splitlines()
    handle = header.split()[0]
    assert chain.split() == ["chain", "A:", "46", "residues"]
    structure = get_by_handle(db_session, handle, expected="STR")
    assert structure.sequence_id is None  # stored on its own
    assert storage.get(structure.storage_uri).decode().startswith("HEADER")


@pytest.mark.integration
def test_unparsable_pdb_fails_and_keeps_nothing(db_session, tmp_path, capsys):
    bad = tmp_path / "bad.pdb"
    bad.write_text("not a structure\n")
    storage = LocalStorage(str(tmp_path / "store"))

    assert cli(["structures", "import", str(bad)], db_session, storage)[0] == 1
    assert "protops: error:" in capsys.readouterr().err
    assert not (tmp_path / "store").exists() or not any((tmp_path / "store").rglob("*.pdb"))


def test_non_utf8_pdb_is_a_runtime_error(tmp_path, capsys):
    gz = tmp_path / "4HHB.pdb"
    gz.write_bytes(b"\x1f\x8b\x08 gzipped, not text")

    assert cli(["structures", "import", str(gz)])[0] == 1
    assert "4HHB.pdb: not UTF-8 text" in capsys.readouterr().err


def test_non_pdb_suffix_is_a_usage_error(capsys):
    assert cli(["structures", "import", "target.cif"])[0] == 2
    assert "expected a .pdb or .ent file" in capsys.readouterr().err


@pytest.mark.integration
def test_export_writes_the_stored_pdb_to_a_file_or_stdout(db_session, tmp_path):
    storage = LocalStorage(str(tmp_path / "store"))
    handle = cli(["structures", "import", str(CRAMBIN)], db_session, storage)[1].split()[0]

    code, out = cli(["structures", "export", handle, "--out", str(tmp_path / "x" / "fold.pdb")], db_session, storage)
    assert code == 0 and "wrote" in out
    assert (tmp_path / "x" / "fold.pdb").read_text() == CRAMBIN.read_text()
    assert cli(["structures", "export", handle], db_session, storage)[1] == CRAMBIN.read_text()


@pytest.mark.integration
def test_export_of_another_kind_of_handle_is_an_error(db_session, tmp_path, capsys):
    assert cli(["structures", "export", "RUN-1"], db_session, LocalStorage(str(tmp_path)))[0] == 1
    assert "not a structure" in capsys.readouterr().err
