"""End to end: `protops run submit --sequences …` → a real docker-compose
mock container → the detached orchestrator process → rows in protops-db,
files in protops-storage → what `protops run status/result` show.

One run per input shape: the run's RUN_ITEM
manifest, and every score pointing at its item's sequence and structure, plus a
generate run with n outputs per item.

Nothing is mocked. Unlike the unit suites this commits for real (the
orchestrator is another process and can't see an open test transaction),
so it deletes what it created afterwards. Needs Docker and DATABASE_URL.
"""

import shutil
import subprocess
import time
from pathlib import Path

import pytest
from sqlalchemy import delete, func, select

from protops_catalog.store import put_structure
from protops_compute import ModelClient
from protops_db import kinds
from protops_db.handles import format_handle
from protops_db.models import Score, SequenceRow, Structure
from protops_db.runs import get_run_inputs

from .conftest import REPO, cli, submit, wait_for_status

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(shutil.which("docker") is None, reason="needs Docker"),
]

FASTA = REPO / "tests/fixtures/example.fasta"
FASTA_RECORDS = 3
PDB_1CRN = (REPO / "tests/protops_catalog/fixtures/pdb_1CRN.pdb").read_text()
# must match the mock service's host port in docker-compose.yml (a mismatch shows up as a health-wait timeout)
SERVICES = {"mock-model": "http://localhost:8101"}  # one model, both tasks


@pytest.fixture(autouse=True, params=["local", "http"])
def transport(request, monkeypatch):
    """The runner reaches the server in-process, or over HTTP with a run token only (K8)."""
    monkeypatch.setenv("PROTOPS_TEST_TRANSPORT", request.param)


def compose(*args: str) -> None:
    subprocess.run(["docker", "compose", "--profile", "models", *args], cwd=REPO, check=True,
                   capture_output=True, text=True)


@pytest.fixture
def container():
    """A fresh mock container (each serves exactly one run), for either task."""
    started = []

    def start(service: str) -> str:
        compose("up", "-d", "--build", "--force-recreate", "--no-deps", service)
        started.append(service)
        url, client, deadline = SERVICES[service], ModelClient(SERVICES[service]), time.monotonic() + 60
        while not client.is_healthy():
            assert time.monotonic() < deadline, f"{service} never became healthy"
            time.sleep(0.3)
        return url

    yield start
    for service in started:
        compose("rm", "-sf", service)


def test_score_run_end_to_end(env, container):
    session, storage = env
    url = container("mock-model")

    handle, run_id = submit(session, storage, "--model-endpoint", url, "--task", "score",
                            "--sequences", str(FASTA), "--param", "delay_s=0.2")
    run = wait_for_status(session, run_id, "succeeded", "failed")

    # DB: every input scored with both metrics, progress complete, timestamps set
    assert run.status == "succeeded", run.error_summary
    assert (run.produced_count, run.processed_count, run.total_expected) == (3, 3, 3)
    assert run.started_at and run.finished_at and run.model_name == "mock-model"
    items = get_run_inputs(session, run_id)
    # sequences only: one item per sequence, each holding just that sequence
    assert list(items) == ["1", "2", "3"]
    assert all(i.refs == ((kinds.SEQUENCE, i.one(kinds.SEQUENCE)),) for i in items.values())
    scores = session.scalars(select(Score).where(Score.run_id == run_id)).all()
    inputs = {i.one(kinds.SEQUENCE) for i in items.values()}
    assert len(scores) == 6 and {s.sequence_id for s in scores} == inputs
    assert {s.input_item_id for s in scores} == {i.id for i in items.values()}  # every score names the item it scored

    # storage: the final report, and the run log it links to (kept for every run)
    report = storage.get(run.report_uri).decode()
    assert "succeeded" in report and "3 / 3" in report and "Full run log" in report
    log_text = storage.get(run.log_uri).decode()
    assert "orchestrator started" in log_text and "done: 3 produced" in log_text

    # CLI-visible
    status = cli(session, storage, "run", "status", handle)
    assert "status:  succeeded" in status and "3 / 3 produced" in status
    result = cli(session, storage, "run", "result", str(run_id), "--format", "csv")
    assert result.splitlines()[0] == "id,parents,sequence,structure,hydrophobic_fraction,length"
    assert len(result.splitlines()) == 4


def test_generate_run_cancelled_mid_way(env, container):
    session, storage = env
    url = container("mock-model")

    handle, run_id = submit(session, storage, "--model-endpoint", url, "--task", "generate",
                            "--sequences", str(FASTA), "--param", "num_per_input=10", "--param", "delay_s=0.3")
    deadline = time.monotonic() + 30
    while session.scalar(select(func.count()).select_from(SequenceRow).where(SequenceRow.run_id == run_id)) < 2:
        assert time.monotonic() < deadline, "no output was written"
        time.sleep(0.3)
        session.expire_all()

    cli(session, storage, "run", "cancel", handle)
    run = wait_for_status(session, run_id, "cancelled", timeout=30)

    generated = session.scalars(select(SequenceRow).where(SequenceRow.run_id == run_id)).all()
    assert 2 <= len(generated) < 30  # stopped part-way through 3 x 10
    items = get_run_inputs(session, run_id)
    assert {g.input_item_id for g in generated} <= {i.id for i in items.values()}  # each came out of one of the run's items
    assert run.finished_at is not None and run.error_summary is None
    assert "cancelled" in storage.get(run.report_uri).decode()
    assert "cancelled by user" in storage.get(run.log_uri).decode()
    assert "status:  cancelled" in cli(session, storage, "run", "status", str(run_id))


# --- one run per input shape ---------------------------------------------------


def _structures(session, storage, count: int) -> list[Structure]:
    """`count` cataloged structures (1CRN), committed so the orchestrator sees them."""
    rows = [put_structure(session, storage, None, PDB_1CRN, "pdb") for _ in range(count)]
    session.commit()
    return rows


def _ids_file(tmp_path: Path, rows) -> str:
    path = tmp_path / "structures.txt"
    path.write_text("".join(f"{format_handle(r)}\n" for r in rows))
    return str(path)


@pytest.mark.parametrize("shape, structures, with_fasta", [
    ("structures only", 2, False), ("N x N", 3, True), ("N x 1", 1, True),  # score takes no "none" (registry)
])
def test_score_run_per_input_shape(env, container, tmp_path, shape, structures, with_fasta):
    """Every item lands in RUN_ITEM, and every score points at its item's sequence and structure."""
    session, storage = env
    url = container("mock-model")
    targets = _structures(session, storage, structures)
    args = []
    if with_fasta:
        args += ["--sequences", str(FASTA)]
    if targets:
        args += ["--structures", _ids_file(tmp_path, targets)]

    _, run_id = submit(session, storage, "--model-endpoint", url, "--task", "score", *args)
    run = wait_for_status(session, run_id, "succeeded", "failed")
    assert run.status == "succeeded", run.error_summary

    items = get_run_inputs(session, run_id)
    sequences = [i.one(kinds.SEQUENCE) for i in items.values()] if with_fasta else []
    expected = {
        "structures only": [(None, t.id) for t in targets],
        "N x N": list(zip(sequences, [t.id for t in targets])),
        "N x 1": [(s, targets[0].id) for s in sequences],
    }[shape]
    assert [(i.one(kinds.SEQUENCE), i.one(kinds.STRUCTURE)) for i in items.values()] == expected
    assert list(items) == [str(n) for n in range(1, len(expected) + 1)]

    scores = session.scalars(select(Score).where(Score.run_id == run_id)).all()
    assert len(scores) == 2 * len(expected)  # length + hydrophobic_fraction per item
    assert {(s.sequence_id, s.structure_id) for s in scores} == set(expected)


def test_generate_run_gives_n_outputs_per_item(env, container, tmp_path):
    """example.fasta against target.pdb (N x 1) with num_per_input=2: two derived sequences per item."""
    session, storage = env
    target = tmp_path / "target.pdb"
    target.write_text(PDB_1CRN)

    _, run_id = submit(session, storage, "--model-endpoint", container("mock-model"), "--task", "generate",
                       "--sequences", str(FASTA), "--structures", str(target), "--param", "num_per_input=2")
    run = wait_for_status(session, run_id, "succeeded", "failed")
    assert run.status == "succeeded", run.error_summary

    items = get_run_inputs(session, run_id)
    assert len(items) == FASTA_RECORDS
    assert len({i.one(kinds.STRUCTURE) for i in items.values()}) == 1  # the one target in every item

    generated = session.scalars(select(SequenceRow).where(SequenceRow.run_id == run_id)).all()
    assert len(generated) == 2 * FASTA_RECORDS
    # each design names the item it came out of, and that item holds both the sequence it was
    # derived from and the backbone it was designed against
    by_id = {i.id: i for i in items.values()}
    assert sorted(str(g.input_item_id) for g in generated) == sorted(2 * [str(i) for i in by_id])
    made_from = {g.input_item_id: dict(by_id[g.input_item_id].refs) for g in generated}
    assert all(set(refs) == {kinds.SEQUENCE, kinds.STRUCTURE} for refs in made_from.values())


# --- bleaching ------------------------------------------------------------------

MIXED_PDB = REPO / "tests/protops_prep/fixtures/mixed.pdb"  # waters, a HEM, an SO4, a DNA chain


def test_inputs_are_bleached_by_the_models_recipe(env, container, tmp_path):
    """the mock's recipe drops waters, ligands and non-protein chains, and skips letters outside the
    20 amino acids. The structure goes in clean; the sequence with an X is left out, with its reason."""
    session, storage = env
    fasta = tmp_path / "two.fasta"
    fasta.write_text(">ok\nMKTAYIAK\n>bad\nMKTAYXAK\n")
    url = container("mock-model")

    _, structure_run = submit(session, storage, "--model-endpoint", url, "--task", "score",
                              "--structures", str(MIXED_PDB))
    run = wait_for_status(session, structure_run, "succeeded", "failed")
    assert run.status == "succeeded", run.error_summary
    [notes] = run.shards[0].prep["notes"].values()  # bleached when the shard started, recorded on it
    assert notes == ["keep_chains: dropped chain C (DNA)", "first_altloc: dropped 1 alternate atom position",
                     "drop_water: removed 3 HOH", "drop_hetatm: removed 1 HEM, 1 SO4"]
    assert "removed 3 HOH" in storage.get(run.log_uri).decode()

    try:
        _, sequence_run = submit(session, storage, "--model-endpoint", container("mock-model"), "--task", "score",
                                 "--sequences", str(fasta))
        run = wait_for_status(session, sequence_run, "succeeded", "failed")
        assert run.status == "succeeded", run.error_summary
        assert len(get_run_inputs(session, sequence_run)) == 2  # every input is stored; bleaching runs at start
        assert run.shards[0].prep["sent"] == 1                  # only the readable sequence was sent
        [skipped] = run.shards[0].prep["skipped"]
        assert skipped["reason"].startswith("X at position 6")
        assert "skipped by reject_outside_alphabet: X at position 6" in storage.get(run.log_uri).decode()
        assert "1 input skipped" in cli(session, storage, "run", "status", str(sequence_run))
    finally:
        # a skipped input was imported but never reached the manifest, so the env cleanup can't see it
        session.rollback()
        session.execute(delete(SequenceRow).where(SequenceRow.sequence == "MKTAYXAK", SequenceRow.run_id.is_(None)))
        session.commit()
