"""Shared by the end-to-end tests: the env their runners use, cleanup of what a test created,
and the CLI helpers (`submit`, `wait_for_status`).

`submit` queues the run with the real CLI (which starts nothing), then starts a runner for
exactly that run (`protops runner run --run RUN-n`), in a thread: the path a user takes, minus the
separate process.

These tests commit for real (the runner opens its own sessions and can't see an open test
transaction), so `env` deletes this test's rows afterwards.
"""

import io
import os
import threading
import time
import uuid
from pathlib import Path

import pytest
from sqlalchemy import delete, select, update

from protops_cli.main import Context, main
from protops_db.database import make_session_factory
from protops_db.models import (
    ComputeHost, ComputeLease, Run, RunInput, RunInputPart, RunShard, Runner as RunnerRow, RunnerClaim, Score,
    SequenceRow, Structure,
)
from protops_runner.runner import Runner
from protops_service.local_port import LocalRunnerPort
from protops_storage.local import LocalStorage

REPO = Path(__file__).parents[2]


@pytest.fixture
def env(tmp_path, monkeypatch, db_engine):
    """The env the spawned orchestrator inherits: same DB, a temp storage root, src on its path."""
    monkeypatch.setenv("STORAGE_TARGET", "local")
    monkeypatch.setenv("STORAGE_LOCAL_PATH", str(tmp_path))
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join([str(REPO / "src"), os.environ.get("PYTHONPATH", "")]))
    session = make_session_factory(db_engine)()
    storage = LocalStorage(str(tmp_path))
    existing = set(session.scalars(select(Run.id)))
    yield session, storage
    _delete_runners(session)
    for server in session.info.get("servers", []):
        server.stop()
    _delete_created_rows(session, existing)
    session.close()


HOST_PREFIX = "e2e-"  # the host rows this suite's runners register


def _delete_runners(session) -> None:
    """The runners `submit` started for this test, their claims, leases and hosts."""
    session.rollback()
    for thread in session.info.get("runner_threads", []):
        thread.join(timeout=30)
    hosts = select(ComputeHost.id).where(ComputeHost.name.startswith(HOST_PREFIX))
    runners = select(RunnerRow.id).where(RunnerRow.host_id.in_(hosts))
    session.execute(delete(RunnerClaim).where(RunnerClaim.runner_id.in_(runners)))
    session.execute(delete(ComputeLease).where(ComputeLease.host_id.in_(hosts)))
    session.execute(update(RunShard).where(RunShard.runner_id.in_(runners)).values(runner_id=None))
    session.execute(delete(RunnerRow).where(RunnerRow.host_id.in_(hosts)))
    session.execute(delete(ComputeHost).where(ComputeHost.name.startswith(HOST_PREFIX)))
    session.commit()


def _delete_created_rows(session, existing_run_ids: set) -> None:
    """Remove this test's runs, their outputs, shards and the inputs they imported.

    Children before parents, following the FKs to `runs` / `sequences`:
    scores (→ runs, sequences, run_inputs) → structures (→ runs, sequences, run_inputs) → generated
    sequences (→ runs, run_inputs) → input parts → input items (→ runs) → imported input sequences → runs. A new table with an
    FK to `runs` or `sequences` needs its own delete here, before its parent.
    """
    session.rollback()
    runs = session.scalars(select(Run).where(Run.id.not_in(existing_run_ids))).all()
    run_ids = [r.id for r in runs]
    # What these runs consumed: their manifest is the only record of it.
    items = select(RunInput.id).where(RunInput.run_id.in_(run_ids))
    inputs = list(session.scalars(select(RunInputPart.ref_id).where(RunInputPart.input_id.in_(items))))
    session.execute(delete(Score).where(Score.run_id.in_(run_ids)))
    session.execute(delete(Structure).where(Structure.run_id.in_(run_ids)))
    session.execute(delete(SequenceRow).where(SequenceRow.run_id.in_(run_ids)))
    session.execute(delete(RunInputPart).where(RunInputPart.input_id.in_(items)))
    session.execute(delete(RunInput).where(RunInput.run_id.in_(run_ids)))
    session.execute(delete(RunShard).where(RunShard.run_id.in_(run_ids)))
    session.execute(delete(Structure).where(Structure.id.in_(inputs)))
    session.execute(delete(SequenceRow).where(SequenceRow.id.in_(inputs)))
    session.execute(delete(Run).where(Run.id.in_(run_ids)))
    session.commit()


def cli(session, storage, *argv: str) -> str:
    out = io.StringIO()
    code = main(list(argv), Context(out=out, make_session=lambda: session, make_storage=lambda: storage))
    assert code == 0, f"protops {' '.join(argv)} exited {code}"
    return out.getvalue()


def submit(session, storage, *argv: str) -> tuple[str, uuid.UUID]:
    """`protops run submit …` → (`RUN-n`, uuid), as it prints them; then a runner serves exactly
    that run (`protops runner run --run RUN-n`), in a thread on its own CPU-only host row."""
    handle, run_id = cli(session, storage, "run", "submit", *argv).splitlines()[0].split()
    factory = make_session_factory(session.get_bind())
    port, runner_storage = LocalRunnerPort(factory, uuid.UUID(run_id), storage), storage
    if os.environ.get("PROTOPS_TEST_TRANSPORT") == "http":   # the runner holds a run token and nothing else (K8)
        port, runner_storage = _over_http(session, factory, storage, uuid.UUID(run_id))
    runner = Runner(runner_storage, uuid.UUID(run_id), port=port,
                    host=f"{HOST_PREFIX}{uuid.uuid4().hex[:6]}", devices=[], heartbeat_s=1, poll_s=0.2)
    thread = threading.Thread(target=runner.run, name=f"e2e-{handle}", daemon=True)
    thread.start()
    session.info.setdefault("runner_threads", []).append(thread)
    return handle, uuid.UUID(run_id)


def _over_http(session, factory, storage, run_id):
    """A real API server in this process, and a port and storage that reach it with a run token only."""
    from protops_config.config import ApiAuthConfig
    from protops_service.tokens import mint
    from protops_storage.api import ApiStorage
    from protops_storage.patient import PatientStorage
    from protops_wire.client import ApiClient
    from protops_wire.http_port import HttpRunnerPort
    from protops_wire.patient import PatientPort
    from protops_wire.token import TokenBox
    from tests.support.live_api import LiveServer, runner_app

    config = ApiAuthConfig(secrets=("e2e-secret",))
    server = LiveServer(runner_app(factory, storage, config)).start()
    session.info.setdefault("servers", []).append(server)
    token = TokenBox(mint(run_id, config))
    return PatientPort(HttpRunnerPort(ApiClient(server.url, token))), PatientStorage(ApiStorage(server.url, token))


def wait_for_status(session, run_id: uuid.UUID, *statuses: str, timeout: float = 60) -> Run:
    deadline = time.monotonic() + timeout
    while True:
        session.expire_all()
        run = session.get(Run, run_id)
        if run.status in statuses:
            if run.status in ("succeeded", "failed", "cancelled"):
                _let_runners_finish(session)   # the last status is committed before the runner's final log upload
            return run
        assert time.monotonic() < deadline, f"run stuck in {run.status!r}; {_run_log_tail(run)}"
        time.sleep(0.3)


def _let_runners_finish(session, seconds: float = 20) -> None:
    """A run is `succeeded` the moment its last page commits; its runner then publishes the final log line and
    exits. Tests that read the log or report right after the status wait for that."""
    for thread in session.info.get("runner_threads", []):
        thread.join(timeout=seconds)
    session.expire_all()


def _run_log_tail(run: Run, lines: int = 15) -> str:
    """The end of the run's own log in storage, so a timeout says what its runner was doing."""
    if run.log_uri is None:
        return "no run log yet (no runner took it, or its model never started?)"
    text = LocalStorage(os.environ["STORAGE_LOCAL_PATH"]).get(run.log_uri).decode()
    return "run log:\n" + "\n".join(text.splitlines()[-lines:])
