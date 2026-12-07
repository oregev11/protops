"""Real ESM-IF through protops: generate designs for a structure, score them against
it, and check what landed in protops-db and the run log. CPU, two designs, ~30 s.

Opt-in: real models are slow and heavy, so this runs only with `PROTOPS_REAL_MODELS=1`,
Docker, and the image built (`scripts/build_base.sh hf-base && scripts/build_model.sh esm_if`):

    PROTOPS_REAL_MODELS=1 DATABASE_URL=… pipenv run pytest -q tests/integration/test_real_esm_if.py
"""

import math
import os
import shutil
import socket
import subprocess
import time

import pytest
from sqlalchemy import select

from protops_compute import ModelClient
from protops_db.handles import format_handle
from protops_db.models import Score, SequenceRow, Structure
from protops_db import kinds
from protops_db.runs import get_run_inputs

from .conftest import REPO, submit, wait_for_status

IMAGE = "protops-model-esm-if:latest"


pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(os.environ.get("PROTOPS_REAL_MODELS") != "1", reason="real models are opt-in: PROTOPS_REAL_MODELS=1"),
    pytest.mark.skipif(shutil.which("docker") is None, reason="needs Docker"),
]

# 1CRN with three waters added: something for bleaching to remove before ESM-IF sees it
WATERS = "".join(
    f"HETATM{900 + n:5d}  O   HOH A{300 + n:4d}    {10.0 + n:8.3f}{10.0:8.3f}{10.0:8.3f}  1.00 20.00           O\n"
    for n in range(3)
)
_1CRN = (REPO / "tests/protops_catalog/fixtures/pdb_1CRN.pdb").read_text()
# before CONECT, where real files keep them: Biopython ignores coordinates after MASTER
PDB_WITH_WATERS = _1CRN.replace("\nCONECT", "\n" + WATERS + "CONECT", 1)
CRAMBIN_LENGTH = 46
METRICS = {"esm_if_ll", "esm_if_perplexity"}


@pytest.fixture
def esm_if():
    """A fresh ESM-IF container on a free port (each container serves one run); returns its URL."""
    if subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True).returncode != 0:
        pytest.skip(f"needs {IMAGE}: scripts/build_base.sh hf-base && scripts/build_model.sh esm_if")
    started = []

    def start() -> str:
        with socket.socket() as s:
            s.bind(("localhost", 0))
            port = s.getsockname()[1]
        started.append(subprocess.run(["docker", "run", "-d", "--rm", "-p", f"{port}:8000", IMAGE],
                                      check=True, capture_output=True, text=True).stdout.strip())
        url, deadline = f"http://localhost:{port}", time.monotonic() + 180  # weights load before the port opens
        while not ModelClient(url).is_healthy():
            assert time.monotonic() < deadline, "ESM-IF never became healthy"
            time.sleep(1)
        return url

    yield start
    for container_id in started:
        subprocess.run(["docker", "rm", "-f", container_id], capture_output=True)


def test_generate_then_score_with_real_esm_if(env, esm_if, tmp_path):
    session, storage = env
    pdb = tmp_path / "1crn_with_waters.pdb"
    pdb.write_text(PDB_WITH_WATERS)

    # generate: 2 designs for the structure; bleaching strips the waters first
    _, gen_id = submit(session, storage, "--model-endpoint", esm_if(), "--task", "generate",
                       "--structures", str(pdb), "--param", "num_samples=2", "--param", "seed=0")
    gen = wait_for_status(session, gen_id, "succeeded", "failed", timeout=300)
    assert gen.status == "succeeded", gen.error_summary
    assert gen.model_name == "esm-if"

    [item] = get_run_inputs(session, gen_id).values()
    assert item.one(kinds.SEQUENCE) is None and item.one(kinds.STRUCTURE) is not None  # a structure-only input
    designs = session.scalars(select(SequenceRow).where(SequenceRow.run_id == gen_id)).all()
    assert len(designs) == 2
    assert {d.input_item_id for d in designs} == {item.id}  # each design names the backbone's input item (IPT-n)
    assert all(len(d.sequence) == CRAMBIN_LENGTH for d in designs)

    # bleaching: the recipe is on the run, and the log says what it removed
    assert [s["step"] for s in gen.prep["recipe"]][:4] == ["keep_chains", "first_altloc", "drop_water", "drop_hetatm"]
    assert list(gen.prep["notes"].values()) == [["drop_water: removed 3 HOH"]]
    assert "removed 3 HOH" in storage.get(gen.log_uri).decode()

    # score: those designs against the same structure (N x 1), on a fresh container
    structure = format_handle(session.get(Structure, item.structure_id))
    _, score_id = submit(session, storage, "--model-endpoint", esm_if(), "--task", "score",
                         "--sequences", f"RUN-{gen.handle}", "--structures", structure)
    scored = wait_for_status(session, score_id, "succeeded", "failed", timeout=300)
    assert scored.status == "succeeded", scored.error_summary

    scores = session.scalars(select(Score).where(Score.run_id == score_id)).all()
    assert {(s.sequence_id, s.structure_id, s.metric) for s in scores} == {
        (d.id, item.structure_id, m) for d in designs for m in METRICS
    }  # one score per metric per pair, nothing else
    for d in designs:
        values = {s.metric: s.value for s in scores if s.sequence_id == d.id}
        assert values["esm_if_ll"] < 0
        assert values["esm_if_perplexity"] == pytest.approx(math.exp(-values["esm_if_ll"]))
