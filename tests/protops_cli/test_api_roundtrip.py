"""The CLI's imports and `run prep` against the real routes, not a fake: the two sides agree on paths, fields and text."""

import io
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from protops_catalog.api import get_session, get_storage_backend, router as catalog_router
from protops_cli.main import Context, main
from protops_cli.remote import Remote
from protops_service.routers.runs import router as runs_router
from protops_storage.local import LocalStorage

pytestmark = pytest.mark.integration

PDB = Path(__file__).resolve().parents[1] / "protops_prep" / "fixtures" / "mixed.pdb"
META = {"name": "m", "version": "1", "tasks": ["generate"], "contract_version": 2, "prep": [{"step": "drop_water"}]}


@pytest.fixture
def cli(db_session, tmp_path):
    app = FastAPI()
    app.include_router(catalog_router)
    app.include_router(runs_router)
    app.dependency_overrides[get_session] = lambda: db_session
    app.dependency_overrides[get_storage_backend] = lambda: LocalStorage(tmp_path / "storage")
    (tmp_path / "storage").mkdir()
    remote = Remote("http://api", None, http=TestClient(app, base_url="http://api"))

    def run(*argv):
        out = io.StringIO()
        code = main(list(argv), Context(out=out, remote=remote))
        return code, out.getvalue()

    return run


def test_import_a_fasta_and_a_pdb_through_the_api_then_prep_over_them(cli, tmp_path, monkeypatch):
    (tmp_path / "in.fasta").write_text(">a\nMKTAYIAK\n")
    code, out = cli("sequences", "import", str(tmp_path / "in.fasta"))
    assert code == 0 and out.splitlines()[0].startswith("SEQ-") and out.endswith("imported 1 sequence (fasta)\n")

    code, out = cli("structures", "import", str(PDB))
    assert code == 0 and out.startswith("STR-") and "  chain A:" in out
    handle = out.split()[0]

    monkeypatch.setattr("protops_job_maker.modelspec.default_compute",
                        lambda endpoint: type("C", (), {"client_factory": staticmethod(lambda url: type("M", (), {"metadata": staticmethod(lambda: META)}))})())
    code, out = cli("run", "prep", "--model-endpoint", "http://m:8001", "--structures", handle)
    assert code == 0 and out.startswith("recipe: drop_water") and out.rstrip().endswith("would be sent")
