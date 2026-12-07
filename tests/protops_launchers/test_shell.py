"""`protops run shell`: which container, where, and the command for it."""

import io

import pytest

from protops_cli.main import Context, main
from protops_db.runs import create_run, set_run_status
from protops_db.workloads import claim_next_shard, create_shard, register_host, register_runner
from protops_launchers import LauncherError, get_launcher
from protops_launchers.shell import resolve_shell_target

pytestmark = pytest.mark.integration


@pytest.fixture
def make_run(db_session):
    def _make(image="protops-model-mock:1", launch_ref="protops-runner-RUN-1-1a2b3c", host="alice-laptop", start=True,
              shards=1, started=1, host_launcher="local", runner_launcher="manual"):
        run = create_run(db_session, model_name="mock", model_version="1", task="score", params={},
                         model_image=image, model_endpoint=None if image else "http://localhost:8101", n_shards=shards)
        for i in range(shards):
            create_shard(db_session, run.id, shard_index=i)
        if start:
            h = register_host(db_session, name=host, devices=[], launcher=host_launcher)
            for _ in range(started):
                runner = register_runner(db_session, host_id=h.id, run_id=run.id, launch_ref=launch_ref,
                                         launcher=runner_launcher)
                claim_next_shard(db_session, runner.id)
            set_run_status(db_session, run.id, "running")
        db_session.flush()
        db_session.refresh(run)
        return run
    return _make


def test_the_models_container_by_default_and_the_runners_with_runner(db_session, make_run):
    run = make_run()
    shard = run.shards[0].hid

    model = resolve_shell_target(db_session, run, this_host="alice-laptop")
    runner = resolve_shell_target(db_session, run, runner=True, this_host="alice-laptop")

    assert (model.shard, model.host, model.launcher, model.container) == (
        shard, "alice-laptop", "local", f"protops-model-{run.hid}-{shard}")
    assert runner.container == "protops-runner-RUN-1-1a2b3c"


@pytest.mark.parametrize("kwargs, finish, match", [
    (dict(start=False), False, "hasn't started: no runner has taken it yet"),
    ({}, True, "is succeeded: its containers are gone"),
    (dict(image=None), False, "is a --model-endpoint container you started yourself"),
    (dict(host="lab-box"), False, "runs on lab-box, not on this machine"),
])
def test_why_there_is_nothing_to_open(db_session, make_run, kwargs, finish, match):
    run = make_run(**kwargs)
    if finish:
        set_run_status(db_session, run.id, "succeeded")
    with pytest.raises(LauncherError, match=match):
        resolve_shell_target(db_session, run, this_host="alice-laptop")


def test_a_runner_without_a_container_has_no_shell(db_session, make_run):
    run = make_run(launch_ref=None)
    with pytest.raises(LauncherError, match="runs as a plain process on alice-laptop"):
        resolve_shell_target(db_session, run, runner=True, this_host="alice-laptop")


def test_local_opens_docker_exec_with_bash_or_sh():
    assert get_launcher("local").shell_command("protops-model-RUN-7-SHD-1") == [
        "docker", "exec", "-it", "protops-model-RUN-7-SHD-1", "sh", "-c",
        "command -v bash >/dev/null && exec bash || exec sh"]


def test_the_cli_runs_it_in_the_terminal(db_session, make_run, monkeypatch):
    monkeypatch.setenv("RUNNER_HOST", "alice-laptop")
    run, ran = make_run(), []

    code = main(["run", "shell", run.hid], Context(out=io.StringIO(), make_session=lambda: db_session,
                                                   interactive=lambda argv: ran.append(argv) or 0))

    assert code == 0 and ran[0][:4] == ["docker", "exec", "-it", f"protops-model-{run.hid}-{run.shards[0].hid}"]


def test_several_running_shards_need_a_shard(db_session, make_run):
    run = make_run(shards=2, started=2)

    with pytest.raises(LauncherError, match=r"has 2 shards running: 0 \(SHD-\d+\), 1 \(SHD-\d+\); pick one with --shard I"):
        resolve_shell_target(db_session, run, this_host="alice-laptop")
    target = resolve_shell_target(db_session, run, this_host="alice-laptop", shard_index=1)
    assert target.container == f"protops-model-{run.hid}-{run.shards[1].hid}"
    with pytest.raises(LauncherError, match="shard 5 isn't running"):
        resolve_shell_target(db_session, run, this_host="alice-laptop", shard_index=5)


@pytest.mark.parametrize("first", ["manual", "compose"])
def test_a_host_first_registered_by_a_terminal_or_compose_runner_opens_with_local(db_session, make_run, first):
    """The host row keeps its first runner's launcher; `runner run` in a terminal (`manual`) or the
    compose runner must not make `run shell` look for a launcher that doesn't exist."""
    run = make_run(host_launcher=first)

    target = resolve_shell_target(db_session, run, this_host="alice-laptop")

    assert target.launcher == "local" and get_launcher(target.launcher)


# --- on the lab box, and a held model -------------------------------------------------


def test_a_shard_on_the_lab_box_opens_over_ssh(db_session, make_run):
    run = make_run(host="lab-1", host_launcher="ssh", runner_launcher="ssh",
                   launch_ref="alice@lab-1:protops-runner-RUN-8-abc123")

    model = resolve_shell_target(db_session, run, this_host="alice-laptop")
    runner = resolve_shell_target(db_session, run, runner=True, this_host="alice-laptop")

    assert (model.launcher, model.where, model.host) == ("ssh", "alice@lab-1", "lab-1")
    assert model.container == f"protops-model-{run.hid}-{run.shards[0].hid}"
    assert runner.container == "protops-runner-RUN-8-abc123"
    argv = get_launcher(model.launcher, target=model.where).shell_command(model.container)
    assert argv[:7] == ["ssh", "-t", "alice@lab-1", "docker", "exec", "-it", model.container]


def test_a_failed_shards_model_can_be_opened_while_its_runner_holds_it(db_session, make_run):
    from datetime import timedelta

    from protops_db.workloads import db_now, roll_up_run, set_shard_status

    run = make_run()
    shard = run.shards[0]
    set_shard_status(db_session, shard.id, "failed", error_summary="CUDA out of memory")
    roll_up_run(db_session, run.id)
    shard.runner.holding_until = db_now(db_session) + timedelta(minutes=30)
    db_session.flush()

    assert resolve_shell_target(db_session, run, this_host="alice-laptop").shard == shard.hid

    shard.runner.holding_until = None   # the hold ended (or `run cancel` ended it)
    db_session.flush()
    with pytest.raises(LauncherError, match="is failed: its containers are gone"):
        resolve_shell_target(db_session, run, this_host="alice-laptop")


def test_a_hand_started_runner_on_an_ssh_box_opens_by_the_boxs_name_as_you(db_session, make_run):
    """The host row's launch ref is whoever registered the box first: don't borrow their ssh user."""
    run = make_run(host="lab-1", host_launcher="ssh", runner_launcher="manual", launch_ref="protops-runner-RUN-8-x")

    target = resolve_shell_target(db_session, run, this_host="alice-laptop")

    assert (target.launcher, target.where) == ("ssh", "lab-1")


def test_a_shard_on_a_cloud_vm_opens_through_its_job_and_node(db_session, make_run):
    """The runner's launch ref is `<job>/<rank>`; `run shell` goes to that node, the model's container or the runner's."""
    run = make_run(host="protops-RUN-8-x-1", host_launcher="skypilot", runner_launcher="skypilot",
                   launch_ref="protops-RUN-8-x/1")

    model = resolve_shell_target(db_session, run, this_host="alice-laptop")
    runner = resolve_shell_target(db_session, run, runner=True, this_host="alice-laptop")

    assert (model.launcher, model.where, model.host) == ("skypilot", "protops-RUN-8-x/1", "protops-RUN-8-x-1")
    assert model.container == f"protops-model-{run.hid}-{run.shards[0].hid}" and runner.container == "protops-runner"
    assert get_launcher(model.launcher, target=model.where).target == "protops-RUN-8-x/1"
