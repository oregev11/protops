"""What every launcher promises, run against each of them.

`local` and `fakecloud` run against a fake Docker; `ssh` against the sshd stand-in of a lab box
(Docker needed, `-m integration`). `skypilot` joins with its fake SkyClient. A new launcher adds a case here
and gets the whole suite.
"""

import time

import pytest

from protops_launchers.base import Launcher
from protops_launchers.fakecloud import FakeCloudLauncher
from protops_launchers.local import LocalLauncher
from protops_launchers.skypilot import SkyPilotLauncher
from tests.protops_launchers.fakes import FakeDocker, FakeSkyClient
from tests.protops_launchers.test_ssh_sshd import images, lab  # noqa: F401  (fixtures for the ssh case)

RUN = "RUN-8"
CLOUD_ENV = {"PROTOPS_API_URL": "https://api.example.org", "PROTOPS_API_TOKEN": "prt1.a.b"}   # what a cloud launcher needs


class Case:
    """A launcher and the two things a test can't do through its interface: make a runner die, and know a missing one."""

    def __init__(self, launcher, die, missing_ref, crashing=None, env=None):
        self.launcher, self.die, self.missing_ref, self._crashing, self.env = launcher, die, missing_ref, crashing, env or {}

    def crashed(self) -> tuple[Launcher, str]:
        """A launcher whose runner has already died at startup, and its ref."""
        launcher = self._crashing() if self._crashing else self.launcher
        ref = launcher.start(RUN, ["--run", RUN], self.env)
        self.die(launcher, ref)
        return launcher, ref


def _fake_docker_case(cls):
    docker = FakeDocker()
    launcher = cls(client=docker, hostname="host", socket_path=__file__)

    def die(_, ref):
        for container in docker.by_name.values():
            container.status = "exited"

    return Case(launcher, die, "protops-runner-gone")


def _skypilot_case():
    client = FakeSkyClient()
    launcher = SkyPilotLauncher(client, gpu=None, image="protops:abc", target="protops-RUN-8-x/0", env={})

    def die(_, ref):
        client.end(ref.rpartition("/")[0], "FAILED", log=["protops runner: can't reach the API"])

    return Case(launcher, die, "protops-gone/0", env=CLOUD_ENV)


def _ssh_case(request):
    make, _ = request.getfixturevalue("lab")

    def die(launcher, ref):
        for _ in range(60):
            if not launcher.alive(ref):
                return
            time.sleep(0.5)

    launcher = make()
    return Case(launcher, die, "lab@127.0.0.1:protops-runner-gone", crashing=lambda: make(image="crasher"),
                env=CLOUD_ENV)   # the ssh launcher refuses to start without the run token; it goes over ssh stdin


@pytest.fixture(params=["local", "fakecloud", "skypilot", pytest.param("ssh", marks=pytest.mark.integration)])
def case(request):
    if request.param == "ssh":
        return _ssh_case(request)
    if request.param == "skypilot":
        return _skypilot_case()
    return _fake_docker_case(LocalLauncher if request.param == "local" else FakeCloudLauncher)


def test_it_follows_the_protocol(case):
    assert isinstance(case.launcher, Launcher) and case.launcher.name


def test_a_started_runner_is_alive_and_has_logs_and_stops(case):
    ref = case.launcher.start(RUN, ["--run", RUN], {**case.env, "PROTOPS_USER": "alice"})

    assert isinstance(ref, str) and ref
    assert case.launcher.alive(ref)
    assert isinstance(case.launcher.logs(ref), list)
    assert case.launcher.stop(ref) is True
    assert not case.launcher.alive(ref)


def test_stopping_what_is_not_there_says_so(case):
    assert case.launcher.stop(case.missing_ref) is False
    assert case.launcher.alive(case.missing_ref) is False
    assert case.launcher.logs(case.missing_ref) == []


def test_a_runner_that_dies_at_startup_is_not_alive(case):
    launcher, ref = case.crashed()

    assert not launcher.alive(ref)
    assert isinstance(launcher.logs(ref), list)   # its last lines, for the error `runner start` shows


def test_the_shell_command_opens_a_shell_in_that_container(case):
    argv = case.launcher.shell_command("protops-model-RUN-8-SHD-1")

    assert isinstance(argv, list) and all(isinstance(part, str) for part in argv)
    assert "exec" in argv and "protops-model-RUN-8-SHD-1" in argv and "-it" in argv
