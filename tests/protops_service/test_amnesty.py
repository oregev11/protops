"""After an API restart, recently-alive runners count as alive. Real commits."""

from datetime import timedelta

import pytest
from sqlalchemy import func, select, update

from protops_db.models import ComputeHost, ComputeLease, Runner as RunnerRow
from protops_service.amnesty import DEFAULT_WINDOW_S, grant_amnesty, window_s
from protops_service.local_port import LocalRunnerPort
from tests.protops_runner.test_runner import queue, world  # noqa: F401  (world is a fixture)
from tests.support.ports import runner_on

pytestmark = pytest.mark.integration


@pytest.fixture
def setup(world):  # noqa: F811
    port = LocalRunnerPort(world.factory, queue(world, shards=1), world.storage)
    runner = runner_on(port, host=f"{world.tag}-host")
    return world, port, runner


def silent(world, runner_id, seconds):
    with world.factory() as session:
        session.execute(update(RunnerRow).where(RunnerRow.id == runner_id)
                        .values(heartbeat_at=func.now() - timedelta(seconds=seconds)))
        session.commit()


def beat_ok(port, runner_id) -> bool:
    return not port.heartbeat(runner_id, active_shards=0, shards_finished=0, check_lost=True).lost


def test_a_runner_silent_for_a_minute_while_the_api_was_down_is_alive_again(setup):
    world, port, runner = setup
    silent(world, runner, 90)                                   # past the 30 s limit: it would be told it is lost
    assert grant_amnesty(world.factory, 600) >= 1
    assert beat_ok(port, runner)


def test_without_the_amnesty_the_same_runner_is_lost(setup):
    world, port, runner = setup
    silent(world, runner, 90)
    assert not beat_ok(port, runner)


def test_a_runner_silent_for_longer_than_the_window_stays_dead(setup):
    world, port, runner = setup
    silent(world, runner, 3600)
    grant_amnesty(world.factory, 600)
    assert not beat_ok(port, runner)


def test_a_stopped_runner_is_left_alone(setup):
    world, port, runner = setup
    port.runner_stopped(runner, exit_reason="done", last_error=None, shards_finished=0, final_beat=True)
    silent(world, runner, 90)
    grant_amnesty(world.factory, 600)
    with world.factory() as session:
        age = session.scalar(select(func.now() - RunnerRow.heartbeat_at).where(RunnerRow.id == runner))
        assert age >= timedelta(seconds=89)


def test_its_open_gpu_leases_and_its_host_are_stamped_too(setup):
    world, port, runner = setup
    host = port.prepare(__import__("protops_wire.dto", fromlist=["PrepareReq"]).PrepareReq(
        shard_index=None, host_name=f"{world.tag}-host", devices=["0"], gpu_type="A10G", launcher="t",
        launch_ref=None)).host_id
    port.claim(runner, shard_index=None, gpus_per_shard=1)
    with world.factory() as session:
        old = func.now() - timedelta(seconds=90)
        session.execute(update(RunnerRow).where(RunnerRow.id == runner).values(heartbeat_at=old))
        session.execute(update(ComputeLease).where(ComputeLease.runner_id == runner).values(heartbeat_at=old))
        session.execute(update(ComputeHost).where(ComputeHost.id == host).values(last_seen_at=old))
        session.commit()
    grant_amnesty(world.factory, 600)
    with world.factory() as session:
        assert session.scalar(select(func.now() - ComputeLease.heartbeat_at).where(ComputeLease.runner_id == runner)) < timedelta(seconds=30)
        assert session.scalar(select(func.now() - ComputeHost.last_seen_at).where(ComputeHost.id == host)) < timedelta(seconds=30)


def test_a_window_of_zero_turns_it_off_and_the_default_is_ten_minutes(setup, monkeypatch):
    world, port, runner = setup
    silent(world, runner, 90)
    assert grant_amnesty(world.factory, 0) == 0 and not beat_ok(port, runner)
    monkeypatch.delenv("PROTOPS_RESTART_AMNESTY_S", raising=False)
    assert window_s() == DEFAULT_WINDOW_S == 600
    monkeypatch.setenv("PROTOPS_RESTART_AMNESTY_S", "30")
    assert window_s() == 30
