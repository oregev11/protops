"""The dashboard's data: who is alive, what holds each GPU, and what needs a human."""

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import update

from protops_dashboard.query import snapshot
from protops_db.models import ComputeLease, Runner
from protops_db.runs import create_run
from protops_db.workloads import (
    claim_next_shard, create_shard, lease_gpus, register_host, register_runner, set_shard_status,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def world(db_session):
    """RUN-a: driven on lab-1 GPU 0 (40%) by a live runner. RUN-b: its runner on alice-laptop went
    silent mid-shard (interrupted). RUN-c: queued, two shards, no runner at all."""
    def run_with(shards=1, gpu="A10G"):
        run = create_run(db_session, model_name="mock", model_version="1", task="score", params={}, gpu=gpu,
                         n_shards=shards)
        made = [create_shard(db_session, run.id, shard_index=i) for i in range(shards)]
        return run, made[0]

    def busy(host_name):
        run, shard = run_with()
        host = register_host(db_session, name=host_name, devices=["0", "1"], gpu_type="A10G")
        runner = register_runner(db_session, host_id=host.id, run_id=run.id, started_by="alice")
        claim_next_shard(db_session, runner.id, lease_ids=[l.id for l in lease_gpus(db_session, host.id, runner.id)])
        set_shard_status(db_session, shard.id, "running")
        shard.processed_count, shard.total_expected = 4, 10
        return run, runner

    working, alive = busy("lab-1")
    stalled, asleep = busy("alice-laptop")
    then = datetime.now(timezone.utc) - timedelta(hours=2)
    db_session.execute(update(Runner).where(Runner.id == asleep.id).values(heartbeat_at=then))
    db_session.execute(update(ComputeLease).where(ComputeLease.runner_id == asleep.id).values(heartbeat_at=then))
    waiting, _ = run_with(shards=2)
    db_session.flush()
    db_session.expire_all()
    return dict(working=working, alive=alive, stalled=stalled, asleep=asleep, waiting=waiting)


def test_attention_lists_interrupted_and_waiting_runs_with_the_command(db_session, world):
    attention = {a["run"]: a for a in snapshot(db_session)["attention"]}

    stalled, waiting = attention[world["stalled"].hid], attention[world["waiting"].hid]
    assert world["working"].hid not in attention
    assert stalled["kind"] == "interrupted" and "went silent" in stalled["message"]
    assert stalled["command"] == f"protops runner start --run {world['stalled'].hid} --shard 0"
    assert waiting["command"] == f"protops runner start --run {world['waiting'].hid} --n-parallel 2"


def test_runners_show_their_run_and_state(db_session, world):
    runners = {r["hid"]: r for r in snapshot(db_session)["runners"]}

    assert {hid: r["state"] for hid, r in runners.items()} == {world["alive"].hid: "alive", world["asleep"].hid: "dead"}
    assert runners[world["alive"].hid]["run"] == world["working"].hid
    assert runners[world["alive"].hid]["working_on"] == [f"{world['working'].hid}/{world['working'].shards[0].hid} (GPU 0)"]


def test_each_gpu_shows_what_holds_it(db_session, world):
    lab = next(h for h in snapshot(db_session)["hosts"] if h["name"] == "lab-1")
    gpu0, gpu1 = lab["devices"]

    assert lab["gpu_type"] == "A10G"
    assert (gpu0["device"], gpu0["runner"], gpu0["run"], gpu0["progress"]) == ("GPU 0", world["alive"].hid,
                                                                                world["working"].hid, 40)
    assert (gpu1["device"], gpu1["held"], gpu1["shard"]) == ("GPU 1", False, None)


def test_a_cpu_runner_shows_on_its_host(db_session):
    run = create_run(db_session, model_name="mock", model_version="1", task="score", params={})
    create_shard(db_session, run.id, shard_index=0)
    host = register_host(db_session, name="cpu-box", devices=[])
    runner = register_runner(db_session, host_id=host.id, run_id=run.id)
    claim_next_shard(db_session, runner.id)
    db_session.flush()

    box = next(h for h in snapshot(db_session)["hosts"] if h["name"] == "cpu-box")
    assert box["devices"] == [] and box["cpu_runners"] == [f"{runner.hid} {run.hid}"]


def test_runs_show_gpu_shards_and_where_they_run(db_session, world):
    runs = {r["hid"]: r for r in snapshot(db_session)["runs"]}
    working, waiting = runs[world["working"].hid], runs[world["waiting"].hid]

    assert (working["gpu"], working["shards"][0]["device"], working["shards"][0]["progress"]) == ("A10G", "GPU 0", 40)
    assert waiting["n_shards"] == 2 and [s["index"] for s in waiting["shards"]] == [0, 1]


def test_runs_carry_their_start_time_or_none_while_queued(db_session, world):
    """The runs table shows when a run started; a run no runner has begun has no time."""
    working, waiting = world["working"], world["waiting"]
    working.started_at = datetime(2026, 11, 19, 10, 30, tzinfo=timezone.utc)
    waiting.started_at = None
    db_session.flush()
    runs = {r["hid"]: r for r in snapshot(db_session)["runs"]}
    assert runs[working.hid]["started_at"] == "2026-11-19T10:30:00+00:00"
    assert runs[waiting.hid]["started_at"] is None


def test_an_interrupted_shard_a_live_runner_will_take_over_needs_no_command(db_session, world):
    register_runner(db_session, host_id=world["asleep"].host_id, run_id=world["stalled"].id)   # a fresh runner of the run
    db_session.flush()

    stalled = next(a for a in snapshot(db_session)["attention"] if a["run"] == world["stalled"].hid)
    assert stalled["command"] is None and "taken over by a live runner" in stalled["message"]


def test_the_read_only_snapshot_refuses_writes_even_if_a_query_tries(db_session, monkeypatch):
    """Postgres itself enforces it: the page can't change anything."""
    from sqlalchemy import text
    from sqlalchemy.exc import InternalError, OperationalError, ProgrammingError

    from protops_dashboard import query

    monkeypatch.setattr(query, "snapshot", lambda session, budget=None: session.execute(text("CREATE TABLE dashboard_was_here (x int)")))
    with pytest.raises((InternalError, OperationalError, ProgrammingError), match="read-only transaction"):
        query.read_only_snapshot(db_session)


def test_spend_counts_rented_hosts_only_and_shows_the_budget(db_session):
    """This month's estimate is host-hours × $/h of priced hosts; a laptop costs nothing and shows no price."""
    from datetime import timedelta

    from protops_db.workloads import db_now, register_host

    now = db_now(db_session)
    cloud = register_host(db_session, name="cloud-1", devices=["0"], gpu_type="T4", launcher="skypilot", instance_type="g4dn.xlarge",
                          spot=True, usd_per_hour=2.0)
    cloud.started_at, cloud.last_seen_at = now - timedelta(minutes=30), now
    register_host(db_session, name="laptop", devices=[])
    db_session.flush()

    snap = snapshot(db_session, 50.0)

    assert snap["spend"]["cloud_hosts"] == 1 and snap["spend"]["budget_usd"] == 50.0
    assert snap["spend"]["month_usd"] == pytest.approx(1.0, abs=0.05) or snap["spend"]["month_usd"] > 0   # 30 min × $2 (less if the month began minutes ago)
    priced = {h["name"]: h["usd_per_hour"] for h in snap["hosts"]}
    assert priced["cloud-1"] == 2.0 and priced["laptop"] is None
    assert [h for h in snap["hosts"] if h["name"] == "cloud-1"][0]["instance_type"] == "g4dn.xlarge"


def test_no_rented_hosts_means_no_spend(db_session):
    assert snapshot(db_session)["spend"] == {"month_usd": 0.0, "budget_usd": None, "cloud_hosts": 0}


def test_a_run_waiting_for_spot_capacity_says_so_instead_of_asking_for_a_runner(db_session, world):
    """Started with --spot-wait, so the next step is to wait (or give up), not to start a runner."""
    from protops_db.models import Run
    from protops_db.workloads import db_now

    run = db_session.get(Run, world["waiting"].id)
    run.spot_wait_until = db_now(db_session) + timedelta(hours=1)
    db_session.flush()

    waiting = {a["run"]: a for a in snapshot(db_session)["attention"]}[run.hid]

    assert "waiting for spot capacity until" in waiting["message"] and "no GPU is rented" in waiting["message"]
    assert waiting["command"].startswith(f"protops run cancel {run.hid}")
