"""Shared fixtures for protops-catalog tests: canned upstream HTTP, no network."""

import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from protops_app.api import app
from protops_catalog.api import get_console_session, get_session, get_storage_backend
from protops_storage.local import LocalStorage

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def uniprot_entry() -> dict:
    """A real UniProtKB response for P69905 (HBA_HUMAN), trimmed to the fields we read."""
    return json.loads((FIXTURES / "uniprot_P69905.json").read_text())


@pytest.fixture
def mock_http():
    """Build an `httpx.Client` whose every request is answered by `handler`."""

    def build(handler) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(handler))

    return build


@pytest.fixture
def pdb_1crn() -> str:
    """The real RCSB PDB file for 1CRN (crambin, one chain)."""
    return (FIXTURES / "pdb_1CRN.pdb").read_text()


@pytest.fixture
def pdb_4hhb() -> str:
    """RCSB 4HHB (deoxyhaemoglobin, chains A-D): header + SEQRES records only, no coordinates."""
    return (FIXTURES / "pdb_4HHB_header.pdb").read_text()


@pytest.fixture
def genbank_np_000508() -> str:
    """A real RefSeq GenPept record (NP_000508.1, hemoglobin alpha, 43 features)."""
    return (FIXTURES / "genbank_NP_000508.gp").read_text()


FASTA_TWO_RECORDS = """\
>sp|P69905|HBA_HUMAN Hemoglobin subunit alpha OS=Homo sapiens
MVLSPADKTNVKAAWGKVGAHAGEYGAEALERMFLSFPTTKTYFPHFDLSHGSAQVKGHGKKVADALTNAVAHVDDMPNALSALSDLHAHKLRVDPVNFKLLSHCLLVTLAAHLPAEFTPAVHASLDKFLASVSTVLTSKYR
>crambin
TTCCPSIVARSNFNVCRLPGTPEAICATYTGCIIIPGATCPGDYAN
"""


@pytest.fixture
def fasta_two_records() -> str:
    return FASTA_TWO_RECORDS


class Guard:
    """Stands in for the DB session / storage on error paths: `get` finds
    nothing, anything else fails the test."""

    def get(self, *_):
        return None

    def __getattr__(self, name):
        raise AssertionError(f"session.{name} used on an error path")


@pytest.fixture
def api():
    """TestClient on the serve app. `api.use(dependency, value)` overrides a
    FastAPI dependency for this test only; DB and storage default to `Guard`."""
    client = TestClient(app)
    client.use = lambda dependency, value: app.dependency_overrides.__setitem__(dependency, lambda: value)
    client.use(get_session, Guard())
    client.use(get_storage_backend, Guard())
    yield client
    app.dependency_overrides.clear()


@pytest.fixture
def db_api(api, db_session, tmp_path):
    """`api` wired to the rolled-back `db_session` and a tmp-dir LocalStorage (`api.storage`)."""
    api.storage = LocalStorage(str(tmp_path))
    api.use(get_session, db_session)
    api.use(get_console_session, db_session)
    api.use(get_storage_backend, api.storage)
    return api
