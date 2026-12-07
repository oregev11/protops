"""The runner container, described once for `local` (Docker SDK) and `ssh` (docker CLI)."""

from protops_launchers.container import runner_container

SPEC = runner_container("protops:abc", "RUN-7", ["--run", "RUN-7"], {"PROTOPS_USER": "alice", "A": "1"},
                        name="protops-runner-RUN-7-x", network="protops", uid=1000, gid=1001, socket_gid=999,
                        stdin_env=True)


def test_the_sdk_and_the_cli_describe_the_same_container():
    kwargs, argv = SPEC.sdk_kwargs(), SPEC.docker_argv()

    assert kwargs["command"] == ["runner", "--run", "RUN-7"] and argv[-3:] == ["runner", "--run", "RUN-7"]
    assert kwargs["user"] == "1000:1001" and argv[argv.index("--user") + 1] == "1000:1001"
    assert kwargs["group_add"] == ["999"] and argv[argv.index("--group-add") + 1] == "999"
    assert set(kwargs["volumes"]) == {"/var/run/docker.sock"}   # the Docker socket and nothing else: no storage mount (K8)
    assert "/var/run/docker.sock:/var/run/docker.sock" in argv and not any(a.startswith("/data") for a in argv)
    assert kwargs["labels"] == {"protops.role": "runner", "protops.run": "RUN-7"}
    assert "protops.role=runner" in argv and "protops.run=RUN-7" in argv
    assert "PROTOPS_USER=alice" in argv and kwargs["environment"]["PROTOPS_USER"] == "alice"


def test_only_the_cli_reads_the_second_env_file_from_stdin():
    argv = SPEC.docker_argv()
    assert argv[argv.index("--env-file") + 1] == "/dev/stdin"   # the run token: in no command line
    assert "env_file" not in SPEC.sdk_kwargs()


def test_a_cloud_runner_gets_the_machines_registry_login_read_only_and_others_get_nothing():
    """The runner pulls models through the host's Docker socket with its OWN client config; without the VM's
    ECR login mounted, the pull was refused and the shard failed with 'its registry doesn't have it'."""
    cloud = runner_container("protops:abc", "RUN-7", ["--run", "RUN-7"], {}, name="r", network="protops", uid=0, gid=0,
                             socket_gid=0, docker_config="/home/ubuntu/.docker")
    assert cloud.sdk_kwargs()["volumes"]["/home/ubuntu/.docker"] == {"bind": "/root/.docker", "mode": "ro"}
    assert "/home/ubuntu/.docker:/root/.docker:ro" in cloud.docker_argv()
    assert not any("/root/.docker" in a for a in SPEC.docker_argv())   # `local` and `ssh` runners mount no login


def test_the_runner_is_told_which_image_it_runs_in():
    """So it can report it when it registers: a run's record names the runner image, not just the commit."""
    assert SPEC.environment["PROTOPS_RUNNER_IMAGE"] == "protops:abc"
    assert "PROTOPS_RUNNER_IMAGE=protops:abc" in SPEC.docker_argv()
