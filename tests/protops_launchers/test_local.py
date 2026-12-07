"""The local launcher: the runner container it starts, against a fake Docker client."""

import os

from protops_launchers.local import LocalLauncher
from tests.protops_launchers.fakes import FakeContainer, FakeDocker

RUN = "RUN-7"


def launcher(docker, **kwargs):
    return LocalLauncher(client=docker, hostname="alice-laptop", socket_path=__file__, **kwargs)


def test_the_runner_container_serves_the_run_next_to_the_docker_socket():
    docker = FakeDocker()
    env = {"PROTOPS_API_URL": "http://localhost:8000", "PROTOPS_API_TOKEN": "prt1.tok.sig", "PROTOPS_USER": "alice",
           "RUNNER_GPUS": ""}

    ref = launcher(docker, image="protops:abc").start(RUN, ["--run", "RUN-7", "--n-parallel", "2"], env)

    [(image, command, options)] = docker.runs
    assert ref.startswith("protops-runner-RUN-7-") and options["name"] == ref
    assert (image, command) == ("protops:abc", ["runner", "--run", "RUN-7", "--n-parallel", "2"])
    environment = options["environment"]
    assert environment["PROTOPS_API_URL"] == "http://host.docker.internal:8000"   # `localhost` is the host, not the container
    assert environment["PROTOPS_API_TOKEN"] == "prt1.tok.sig"
    assert (environment["RUNNER_HOST"], environment["PROTOPS_LAUNCHER"], environment["PROTOPS_LAUNCH_REF"]) == (
        "alice-laptop", "local", ref)   # one host row for every runner on this machine: one set of GPU leases
    assert environment["PROTOPS_MODEL_NETWORK"] == options["network"] == "protops"
    assert environment["PROTOPS_LOCALHOST_ALIAS"] == "host.docker.internal"
    assert not any(name in environment for name in ("DATABASE_URL", "STORAGE_TARGET", "STORAGE_LOCAL_PATH"))
    assert list(options["volumes"]) == [__file__]                                  # only the Docker socket: no storage mount (K8)
    assert options["extra_hosts"] == {"host.docker.internal": "host-gateway"}
    assert options["user"] == f"{os.getuid()}:{os.getgid()}" and options["group_add"] == [str(os.stat(__file__).st_gid)]
    assert options["labels"] == {"protops.role": "runner", "protops.run": "RUN-7"}


def test_the_network_is_created_when_missing_and_finished_runners_are_cleared():
    finished = FakeContainer("protops-runner-old")
    docker = FakeDocker(networks=(), finished=[finished])

    launcher(docker).start(RUN, [], {})

    assert docker.created_networks == ["protops"] and finished.removed


def test_logs_and_stop():
    docker = FakeDocker()
    local = launcher(docker)
    ref = local.start(RUN, [], {})

    assert local.logs(ref) == ["boot", "no route to db"]
    assert local.stop(ref) is True
    assert docker.by_name[ref].stopped and docker.by_name[ref].removed
    assert local.logs("protops-runner-gone") == [] and local.stop("protops-runner-gone") is False


def test_the_runner_is_told_this_machines_gpus_and_their_type(monkeypatch):
    """Inside its container there's no nvidia-smi: without this it would find no GPUs."""
    from protops_core import gpus

    monkeypatch.setattr(gpus, "detect_gpus", lambda: (["0", "1"], "A10G"))
    docker = FakeDocker()
    launcher(docker).start(RUN, [], {})
    launcher(docker).start(RUN, [], {"RUNNER_GPUS": "1"})   # yours wins
    monkeypatch.setattr(gpus, "detect_gpus", lambda: ([], None))
    launcher(docker).start(RUN, [], {})                     # a laptop with no GPU

    envs = [options["environment"] for _, _, options in docker.runs]
    assert [(e["RUNNER_GPUS"], e.get("RUNNER_GPU_TYPE")) for e in envs] == [("0,1", "A10G"), ("1", None), ("none", None)]


def test_a_runner_is_alive_while_its_container_runs():
    docker = FakeDocker()
    local = launcher(docker)
    ref = local.start(RUN, [], {})

    assert local.alive(ref)
    docker.by_name[ref].status = "exited"
    assert not local.alive(ref) and not local.alive("protops-runner-gone")


def test_an_explicit_runner_host_wins():
    docker = FakeDocker()
    launcher(docker).start(RUN, [], {"RUNNER_HOST": "lab-box"})
    assert docker.runs[0][2]["environment"]["RUNNER_HOST"] == "lab-box"


def test_an_api_url_that_is_not_local_is_left_as_it_is():
    docker = FakeDocker()
    launcher(docker).start(RUN, [], {"PROTOPS_API_URL": "https://api.lab.example", "PROTOPS_API_TOKEN": "t"})
    assert docker.runs[0][2]["environment"]["PROTOPS_API_URL"] == "https://api.lab.example"


def test_the_machine_is_named_as_docker_names_it_not_by_the_containers_hostname(monkeypatch):
    """The API starts runners from inside its own container, whose hostname is its id: the host row (and so
    `run shell`'s "is it on this machine") must carry the Docker host's name."""
    monkeypatch.delenv("RUNNER_HOST", raising=False)
    docker = FakeDocker()
    docker.info = lambda: {"Name": "alice-laptop"}
    assert LocalLauncher(client=docker).hostname == "alice-laptop"
    monkeypatch.setenv("RUNNER_HOST", "lab-1")   # an explicit name wins
    assert LocalLauncher(client=docker).hostname == "lab-1"


def test_an_empty_runner_host_is_not_a_name(monkeypatch):
    monkeypatch.setenv("RUNNER_HOST", "")   # compose sets unset variables to empty
    docker = FakeDocker()
    docker.info = lambda: {"Name": "alice-laptop"}
    assert LocalLauncher(client=docker).hostname == "alice-laptop"
