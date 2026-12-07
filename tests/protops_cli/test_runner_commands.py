"""`protops runners list / stop` and the runner on `run status`."""

import io
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import update

from protops_cli.main import Context, main
from protops_db.models import Runner
from protops_db.runs import create_run
from protops_db.workloads import claim_next_shard, create_shard, lease_gpus, register_host, register_runner
from protops_launchers import base

pytestmark = pytest.mark.integration


def cli(db_session, *argv):
    out = io.StringIO()
    code = main(list(argv), Context(out=out, make_session=lambda: db_session))
    return code, out.getvalue()


@pytest.fixture
def busy_runner(db_session):
    """A runner on alice-laptop (one A10G) working on shard 0 of a run, on GPU 0."""
    run = create_run(db_session, model_name="mock", model_version="1", task="score", params={}, gpu="A10G")
    shard = create_shard(db_session, run.id, shard_index=0)
    host = register_host(db_session, name="alice-laptop", devices=["0"], gpu_type="A10G")
    runner = register_runner(db_session, host_id=host.id, run_id=run.id, started_by="alice", launcher="local",
                             launch_ref="protops-runner-RUN-1-1a2b3c")
    claim_next_shard(db_session, runner.id, lease_ids=[l.id for l in lease_gpus(db_session, host.id, runner.id)])
    db_session.flush()
    db_session.expire_all()
    return runner, run, shard


def test_list_shows_each_runner_and_what_it_works_on(db_session, busy_runner):
    runner, run, shard = busy_runner
    code, out = cli(db_session, "runners", "list")

    header, row = out.splitlines()[:2]
    assert code == 0 and header.split()[:6] == ["RNR", "HOST", "RUN", "ROLE", "BY", "STATE"]
    assert row.split()[:6] == [runner.hid, "alice-laptop", run.hid, "-", "alice", "alive"]
    assert row.endswith(f"{run.hid}/{shard.hid} (GPU 0)")


def test_a_parent_and_its_children_are_labelled(db_session, busy_runner):
    runner, run, _ = busy_runner
    child = register_runner(db_session, host_id=runner.host_id, run_id=run.id, parent_id=runner.id, started_by="alice")
    db_session.flush()

    out = cli(db_session, "runners", "list", "--run", run.hid)[1]

    roles = {line.split()[0]: line.split()[3] for line in out.splitlines()[1:]}
    assert roles == {runner.hid: "parent", child.hid: "child"}


def test_alive_hides_stopped_and_silent_runners(db_session, busy_runner):
    runner, run, _ = busy_runner
    db_session.execute(update(Runner).where(Runner.id == runner.id)
                       .values(heartbeat_at=datetime.now(timezone.utc) - timedelta(hours=2)))
    db_session.expire_all()

    assert runner.hid in cli(db_session, "runners", "list")[1]
    assert cli(db_session, "runners", "list", "--alive")[1].strip() == "no runners"
    assert "dead" in cli(db_session, "runners", "list", "--run", run.hid)[1]


def test_stop_drains_the_runner_and_its_children(db_session, busy_runner):
    runner, run, shard = busy_runner
    child = register_runner(db_session, host_id=runner.host_id, run_id=run.id, parent_id=runner.id)
    db_session.flush()

    code, out = cli(db_session, "runners", "stop", runner.hid)

    assert code == 0 and "draining" in out
    assert (runner.status, child.status) == ("draining", "draining") and shard.runner_id == runner.id
    runner.status, runner.exit_reason = "stopped", "stopped"
    assert "stopped (drained)" in cli(db_session, "runners", "list")[1]


def test_stop_now_hands_shards_back_and_stops_its_container(db_session, busy_runner, monkeypatch):
    runner, _, shard = busy_runner
    stopped = []

    class FakeLocal:
        name = "local"

        def stop(self, ref):
            stopped.append(ref)
            return True
            return True

    monkeypatch.setattr(base, "LAUNCHERS", {"local": FakeLocal})
    code, out = cli(db_session, "runners", "stop", runner.hid, "--now")

    assert code == 0 and f"{runner.hid} stopped; handed back {shard.hid}" in out
    assert shard.runner_id is None and stopped == ["protops-runner-RUN-1-1a2b3c"]
    assert [lease.device for lease in shard.leases] == ["0"]   # its model may still run there: the lease stays


def test_status_names_the_host_and_gpu(db_session, busy_runner):
    runner, run, shard = busy_runner
    _, out = cli(db_session, "run", "status", run.hid)
    assert f"shard 0: {shard.hid} queued — {runner.hid} (alive) on alice-laptop GPU 0" in out


def test_stop_now_says_when_the_container_is_not_on_this_machine(db_session, busy_runner, monkeypatch):
    runner, _, _ = busy_runner

    class Elsewhere:
        name = "local"

        def stop(self, ref):
            return False

    monkeypatch.setattr(base, "LAUNCHERS", {"local": Elsewhere})
    assert "not stopped here (no container protops-runner-RUN-1-1a2b3c on this machine)" in cli(
        db_session, "runners", "stop", runner.hid, "--now")[1]
