"""The fakecloud launcher: K "VMs" per start, each a plain runner on its own spot host."""

import pytest

from protops_launchers import LauncherError, get_launcher
from protops_launchers.base import LAUNCHERS, split_n_parallel
from protops_launchers.fakecloud import FakeCloudLauncher, fakecloud_factory
from tests.protops_launchers.fakes import FakeDocker

RUN = "RUN-7"


def cloud(docker):
    return FakeCloudLauncher(client=docker, hostname="laptop", socket_path=__file__)


@pytest.mark.parametrize("args, expected", [
    (["--run", "RUN-7", "--n-parallel", "3", "--gpu", "T4"], (3, ["--run", "RUN-7", "--gpu", "T4"])),
    (["--run", "RUN-7", "--n-parallel=2"], (2, ["--run", "RUN-7"])),
    (["--run", "RUN-7"], (1, ["--run", "RUN-7"])),
])
def test_n_parallel_is_given_to_the_cloud_not_to_the_runner(args, expected):
    assert split_n_parallel(args) == expected


def test_it_is_not_a_launcher_unless_a_test_registers_it(monkeypatch):
    with pytest.raises(LauncherError, match="unknown launcher 'fakecloud'"):
        get_launcher("fakecloud")
    monkeypatch.setitem(LAUNCHERS, "fakecloud", fakecloud_factory)
    assert get_launcher("fakecloud").name == "fakecloud"


def test_each_node_is_a_plain_runner_on_its_own_spot_host():
    docker = FakeDocker()

    ref = cloud(docker).start(RUN, ["--run", "RUN-7", "--n-parallel", "3"], {"PROTOPS_USER": "alice"})

    assert ref == docker.runs[0][2]["name"] and ref.endswith("-n0")
    assert [command for _, command, _ in docker.runs] == [["runner", "--run", "RUN-7"]] * 3   # no parent, no --n-parallel
    envs = [options["environment"] for _, _, options in docker.runs]
    hosts = [e["RUNNER_HOST"] for e in envs]
    assert len(set(hosts)) == 3 and all(h.startswith("fakecloud-") for h in hosts)   # a host row, and GPU leases, each
    assert {(e["RUNNER_SPOT"], e["RUNNER_USD_PER_HOUR"], e["RUNNER_GPUS"], e["PROTOPS_LAUNCHER"]) for e in envs} == {
        ("1", "0.35", "0", "fakecloud")}
    assert [e["PROTOPS_LAUNCH_REF"] for e in envs] == [options["name"] for _, _, options in docker.runs]


def test_stop_alive_and_logs_cover_the_whole_job():
    docker = FakeDocker()
    fake = cloud(docker)
    ref = fake.start(RUN, ["--run", "RUN-7", "--n-parallel", "2"], {})

    assert fake.alive(ref) and len(fake.logs(ref)) == 4   # two lines from each node
    docker.by_name[ref].status = "exited"
    assert fake.alive(ref)                                 # one node is gone, the job lives
    assert fake.stop(ref) and all(c.stopped and c.removed for c in docker.by_name.values())
    assert not fake.alive(ref) and not fake.stop(ref)


def test_a_reclaim_kills_one_node_at_once_and_relaunches_it_on_a_new_host():
    docker = FakeDocker()
    fake = cloud(docker)
    ref = fake.start(RUN, ["--run", "RUN-7", "--n-parallel", "2"], {})
    first_hosts = [options["environment"]["RUNNER_HOST"] for _, _, options in docker.runs]

    new_ref = fake.reclaim(ref, 1)

    victim = docker.by_name[ref.replace("-n0", "-n1")]
    assert victim.killed and not victim.stopped                   # no SIGTERM drain: the VM is just gone
    assert not docker.by_name[ref].killed                         # the other node goes on
    assert new_ref.endswith("-n1r1")
    new_host = docker.runs[-1][2]["environment"]["RUNNER_HOST"]
    assert new_host not in first_hosts and new_host.endswith("-1r1")   # a new VM: its model is gone, the shard restarts
    assert fake.reclaim(ref, 1).endswith("-n1r2")                 # and again: it finds the current one
