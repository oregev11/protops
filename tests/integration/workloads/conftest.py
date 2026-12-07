"""Stage-1 end-to-end fixtures: real Postgres, real Docker, runner
containers started by the local launcher, the mock model as their sibling.

Each test gets its own host name (`e2e-<random>-host`) and remembers the runs it made; everything it
made (rows, containers) is removed afterwards. Rows are committed for real: the runners are other
processes. CPU runs only: there is no GPU in CI (GPU-lease exclusivity is tested at the DB level,
`tests/protops_db/test_workloads.py`).
"""

import os
import shutil
import subprocess
import time
import uuid
from pathlib import Path

import pytest
from sqlalchemy import delete, select, update

from protops_db import kinds
from protops_db.database import make_session_factory
from protops_db.models import (
    ComputeHost, ComputeLease, Run, RunInput, RunInputPart, RunShard, Runner, RunnerClaim, Score, SequenceRow,
)
from protops_db.runs import InputItem, add_run_inputs, create_run
from protops_db.workloads import create_shard
from protops_job_maker.shards import split_items
from protops_config.config import ApiAuthConfig
from protops_service.routers.runs import router as runs_router
from protops_storage.local import LocalStorage
from tests.support.live_api import LiveServer, runner_app

REPO = Path(__file__).parents[3]
MODEL_IMAGE = "protops-model-mock-model:latest"
ITEMS = ("MKTAYIAK", "GGSSAAKL", "MVLSPADK", "MKVLAAGI", "MSTNPKPQ", "MAAGRRKL", "MQIFVKTL", "MSDKIIHL")
# 8 inputs, 2 metrics each; most scenarios use the first 6

# `pytestmark` here does nothing for the test modules beside this file: in a conftest it applies
# only to tests defined in the conftest itself. That is exactly how `test_stage2.py` ended up in the
# *fast* suite, silently skipping for want of a database. Kept (harmless) only so the
# mistake is not re-introduced by someone adding it back; the marker that actually applies comes
# from the root conftest's `pytest_collection_modifyitems`, which derives it from the fixtures a
# test requests, so no file has to remember it.
pytestmark = [pytest.mark.integration]


def docker(*args: str, check: bool = True) -> str:
    return subprocess.run(["docker", *args], check=check, capture_output=True, text=True).stdout.strip()


@pytest.fixture(scope="session")
def images():
    """The runner image (`protops:latest`, this checkout) and the mock model, built once per session."""
    if shutil.which("docker") is None:
        pytest.skip("needs Docker")
    for service, profile in (("api", None), ("mock-model", "models")):
        cmd = ["docker", "compose", *(["--profile", profile] if profile else []), "build", service]
        subprocess.run(cmd, cwd=REPO, check=True, capture_output=True, text=True)


class World:
    """One test's host name, runs, storage and the helpers to drive them."""

    def __init__(self, factory, tag: str, storage_root: Path):
        self.factory, self.tag, self.host = factory, tag, f"{tag}-host"
        self.storage_root = storage_root
        self.storage = LocalStorage(str(storage_root))
        self.run_ids: list[uuid.UUID] = []

    api_url: str = ""   # the API the runners work for (set by the `world` fixture)

    def env(self, **extra) -> dict:
        """What `protops runner start` passes a runner container: the API's address, and a CPU-only machine of its own.
        A runner gets no DB and no storage setting; the launcher adds its run token."""
        return {"PROTOPS_API_URL": self.api_url, "PROTOPS_USER": "alice", "RUNNER_GPUS": "none",
                "RUNNER_HOST": self.host, "RUNNER_DRAIN_TIMEOUT_S": "5", **extra}

    def queue(self, delay_s: float = 0.5, shards: int = 1, items: int = 6, gpu: str | None = None) -> uuid.UUID:
        """A queued image run of the mock model over the first `items` inputs, in `shards` shards; committed."""
        with self.factory() as session:
            refs = [SequenceRow.new_reference(s, source="e2e") for s in ITEMS[:items]]
            session.add_all(refs)
            session.flush()
            run = create_run(session, model_name="protops-model-mock-model", model_version="latest", task="score",
                             params={"delay_s": delay_s}, gpu=gpu, n_shards=shards, submitted_by="alice",
                             model_image=MODEL_IMAGE)
            add_run_inputs(session, run.id, [InputItem(str(n), ((kinds.SEQUENCE, r.id),)) for n, r in enumerate(refs, 1)])
            ranges = split_items(items, shards) if shards > 1 else [(None, None)]
            for index, (item_from, item_to) in enumerate(ranges):
                create_shard(session, run.id, shard_index=index, item_from=item_from, item_to=item_to)
            session.commit()
            self.run_ids.append(run.id)
            return run.id

    def start_runner(self, run_id, *args: str) -> str:
        """A runner container for the run (the local launcher), waiting until it registers."""
        from protops_launchers import start_runner

        hid = self.run(run_id).hid
        _, _, ref = start_runner(self.factory, hid, ["--run", hid, *args], env=self.env())
        return ref

    def run(self, run_id) -> Run:
        with self.factory() as session:
            run = session.get(Run, run_id)
            _ = run.shards  # load before the session closes
            session.expunge_all()
            return run

    def wait(self, run_id, *statuses: str, timeout: float = 150) -> Run:
        deadline = time.monotonic() + timeout
        while (run := self.run(run_id)).status not in statuses:
            assert time.monotonic() < deadline, f"{run.hid} stuck in {run.status}"
            time.sleep(1)
        return run

    def scores(self, run_id) -> list[tuple[str, str]]:
        """(input item, metric) of every score written: each must appear exactly once."""
        with self.factory() as session:
            return list(session.execute(
                select(RunInput.item, Score.metric).join(RunInput, RunInput.id == Score.input_item_id)
                .where(Score.run_id == run_id)).tuples())

    def claims(self, run_id) -> list[tuple[str, str | None]]:
        with self.factory() as session:
            return list(session.execute(
                select(Runner.hid, RunnerClaim.outcome).join(Runner, Runner.id == RunnerClaim.runner_id)
                .join(RunShard, RunShard.id == RunnerClaim.shard_id).where(RunShard.run_id == run_id)
                .order_by(RunnerClaim.claimed_at)).tuples())

    def runners(self, launch_ref: str) -> list[Runner]:
        """The runner rows of one launch: the runner, or a `--n-parallel` parent and its children."""
        with self.factory() as session:
            rows = list(session.scalars(select(Runner).where(Runner.launch_ref == launch_ref).order_by(Runner.handle)))
            session.expunge_all()
            return rows

    def runner(self, launch_ref: str) -> Runner:
        return self.runners(launch_ref)[0]

    def runner_done(self, launch_ref: str, timeout: float = 90) -> Runner:
        """Wait until that launch's runner (the parent, for --n-parallel) has exited."""
        deadline = time.monotonic() + timeout
        while (row := self.runner(launch_ref)).status != "stopped":
            assert time.monotonic() < deadline, f"{row.hid} still {row.status}"
            time.sleep(0.5)
        return row

    def model_containers(self) -> list[str]:
        """This test's model containers that are running now."""
        names = docker("ps", "--filter", "label=protops.role=model", "--format", "{{.Names}}").splitlines()
        hids = {self.run(run_id).hid for run_id in self.run_ids}
        return [n for n in names if any(n.startswith(f"protops-model-{hid}-") for hid in hids)]


@pytest.fixture
def world(images, db_engine, tmp_path):
    """One test's world, with a real API in a thread: the only holder of the DB and the storage. Its runners reach it
    at `host.docker.internal` (it listens on all interfaces) and hold a run token and nothing else (K8)."""
    world = World(make_session_factory(db_engine), f"e2e-{uuid.uuid4().hex[:6]}", tmp_path / "storage")
    world.storage_root.mkdir(exist_ok=True)
    app = runner_app(world.factory, world.storage, ApiAuthConfig(secrets=("e2e-secret",)))
    app.include_router(runs_router)
    server = LiveServer(app, host="0.0.0.0").start()
    world.api_url = server.url
    yield world
    server.stop()
    _clean_up(world)


def _clean_up(world: World) -> None:
    """Containers first (they write), then rows, children before parents."""
    hids = {world.run(run_id).hid for run_id in world.run_ids}
    for name in docker("ps", "-a", "--filter", "label=protops.role", "--format", "{{.Names}}").splitlines():
        if any(name.startswith((f"protops-model-{hid}-", f"protops-runner-{hid}-")) for hid in hids):
            docker("rm", "-f", name, check=False)
    with world.factory() as session:
        runs = world.run_ids
        hosts = select(ComputeHost.id).where(ComputeHost.name == world.host)
        runners = select(Runner.id).where(Runner.host_id.in_(hosts))
        items = select(RunInput.id).where(RunInput.run_id.in_(runs))
        inputs = list(session.scalars(select(RunInputPart.ref_id).where(RunInputPart.input_id.in_(items))))
        session.execute(update(RunShard).where(RunShard.run_id.in_(runs)).values(runner_id=None))
        session.execute(update(Runner).where(Runner.id.in_(runners)).values(parent_id=None))
        for statement in (
            delete(RunnerClaim).where(RunnerClaim.runner_id.in_(runners)),
            delete(ComputeLease).where(ComputeLease.host_id.in_(hosts)),
            delete(Score).where(Score.run_id.in_(runs)),
            delete(RunShard).where(RunShard.run_id.in_(runs)),
            delete(RunInputPart).where(RunInputPart.input_id.in_(items)),
            delete(RunInput).where(RunInput.run_id.in_(runs)),
            delete(SequenceRow).where(SequenceRow.id.in_(inputs)),
            delete(Runner).where(Runner.id.in_(runners)),
            delete(Run).where(Run.id.in_(runs)),
            delete(ComputeHost).where(ComputeHost.name == world.host),
        ):
            session.execute(statement)
        session.commit()
