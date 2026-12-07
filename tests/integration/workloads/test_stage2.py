"""Stage-2 end-to-end tests: the laptop submits, a
runner starts **on the lab box over ssh**, and the run finishes there.

The lab box is a stand-in (`tests/fixtures/sshd`): sshd + the docker CLI on this machine's Docker
socket, with its own `~/.protops.env`. So the runner the ssh launcher starts is a real runner
container (`protops:latest`, this checkout), and its models are real mock-model siblings, exactly
as on a lab box. CPU only: CI has no GPU (GPU-lease exclusivity is proven at the DB level, and by
hand on the real box: scripts/lab/smoke.sh). Slow by nature (~2 min).
"""

import os
import subprocess
import time
import uuid
from collections import Counter
from pathlib import Path

import pytest
from sqlalchemy import select

from protops_db.models import Runner
from protops_launchers import start_runner

from .conftest import docker

FIXTURE = Path(__file__).parents[2] / "fixtures" / "sshd"
EXPECTED = Counter({(str(n), metric): 1 for n in range(1, 7) for metric in ("hydrophobic_fraction", "length")})


@pytest.fixture(scope="module")
def sshd_image(images):
    tag = f"protops-test-sshd:{uuid.uuid4().hex[:6]}"
    docker("build", "-q", "-t", tag, str(FIXTURE))
    yield tag
    docker("rmi", "-f", tag, check=False)


@pytest.fixture
def lab(world, sshd_image, tmp_path, monkeypatch):
    """A stand-in lab box whose `~/.protops.env` says where this test's API is, and its host name.
    Returns `start(run_id, *runner_args, user=…)`: `runner start --launcher ssh` from the laptop."""
    key = tmp_path / "id"
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)], check=True)
    name = f"protops-test-lab-{world.tag}"
    world.storage_root.chmod(0o777)   # the box's user is not this one (it is in CI): its runner must write here
    port_of_api = world.api_url.rsplit(":", 1)[-1]   # the box says only where the API is; the run token arrives over ssh
    lab_env = "\n".join([f"PROTOPS_API_URL=http://host.docker.internal:{port_of_api}",
                         f"RUNNER_HOST={world.host}", "RUNNER_GPUS=none", "RUNNER_DRAIN_TIMEOUT_S=5"])
    docker("run", "-d", "--name", name, "-p", "127.0.0.1::22", "-v", "/var/run/docker.sock:/var/run/docker.sock",
           "-e", f"AUTHORIZED_KEY={(tmp_path / 'id.pub').read_text().strip()}", "-e", f"LAB_ENV={lab_env}", sshd_image)
    port = docker("port", name, "22/tcp").rsplit(":", 1)[-1]
    monkeypatch.setenv("PROTOPS_SSH_OPTIONS", f"-p {port} -i {key} -o StrictHostKeyChecking=no "
                                              "-o UserKnownHostsFile=/dev/null -o LogLevel=ERROR")
    for _ in range(150):
        if subprocess.run(["ssh", "-o", "BatchMode=yes", *os.environ["PROTOPS_SSH_OPTIONS"].split(), "lab@127.0.0.1",
                           "true"], capture_output=True).returncode == 0:
            break
        time.sleep(0.2)

    def start(run_id, *args: str, user: str = "alice") -> str:
        hid = world.run(run_id).hid
        _, launcher, ref = start_runner(world.factory, hid, ["--run", hid, *args], launcher="ssh",
                                        ssh="lab@127.0.0.1", env={"PROTOPS_USER": user, "PROTOPS_API_URL": world.api_url})
        assert launcher == "ssh" and ref.startswith("lab@127.0.0.1:protops-runner-")
        return ref

    yield start
    docker("rm", "-f", name, check=False)


def test_1_the_laptop_starts_a_runner_on_the_lab_box_and_the_run_finishes_there(world, lab):
    """Submit here, `runner start --launcher ssh --n-parallel 2`, and nothing on the laptop keeps
    running: `start_runner` has returned (the lid can close), the box runs both shards to the end."""
    run_id = world.queue(shards=2)

    ref = lab(run_id, "--n-parallel", "2")   # returns as soon as the parent registered: the laptop is free

    run = world.wait(run_id, "succeeded", "failed")
    assert run.status == "succeeded", run.error_summary
    assert Counter(world.scores(run_id)) == EXPECTED                       # every item written once
    parent, *children = world.runners(ref)
    assert parent.launcher == "ssh" and len(children) == 2
    assert {c.started_by for c in [parent, *children]} == {"alice"}         # sent from the laptop
    assert world.runner_done(ref).exit_reason == "done"


def test_2_a_runner_killed_on_the_box_is_resumed_from_its_cursor_and_adopts_the_model(world, lab):
    run_id = world.queue(delay_s=1.0)
    first = lab(run_id)
    runner_container = first.rpartition(":")[2]
    deadline = time.monotonic() + 60
    while not world.scores(run_id):                                        # some items written
        assert time.monotonic() < deadline
        time.sleep(0.5)

    docker("kill", runner_container)                                       # the runner dies; its model lives on
    deadline = time.monotonic() + 90
    while not _interrupted(world, run_id):                                 # past RUNNER_ALIVE_S, on the DB clock
        assert time.monotonic() < deadline, "the killed runner never went silent"
        time.sleep(1)
    lab(run_id)                                                            # anyone resumes it, on the box

    run = world.wait(run_id, "succeeded", "failed")
    assert run.status == "succeeded", run.error_summary
    assert Counter(world.scores(run_id)) == EXPECTED                       # exactly once across the takeover


def _interrupted(world, run_id) -> bool:
    """The run's shard is held by a runner the DB no longer hears from."""
    from protops_db.workloads import db_now, runner_state

    with world.factory() as session:
        shard = world.run(run_id).shards[0]
        runner = session.get(Runner, shard.runner_id) if shard.runner_id else None
        return runner is not None and runner_state(runner, db_now(session)) == "dead"


def test_3_two_users_runners_on_the_box_share_one_host_row(world, lab):
    """Two people, two runs, one lab box: one `compute_hosts` row (the box's name), so their GPU
    leases are counted together; each runner says who started it."""
    alice_run, dana_run = world.queue(), world.queue()

    refs = [lab(alice_run, user="alice"), lab(dana_run, user="dana")]

    for run_id in (alice_run, dana_run):
        assert world.wait(run_id, "succeeded", "failed").status == "succeeded"
    with world.factory() as session:
        rows = [session.scalars(select(Runner).where(Runner.launch_ref == ref)).one() for ref in refs]
        assert len({r.host_id for r in rows}) == 1
        assert [r.started_by for r in rows] == ["alice", "dana"]
