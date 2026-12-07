"""The runner container, described once for every launcher that runs it with Docker:
`local` hands it to the Docker SDK, `ssh` turns it into a `docker run` command line for the lab box. One builder, so the two can't drift.

    spec = runner_container("protops:latest", "RUN-7", ["--run", "RUN-7"], {"PROTOPS_USER": "alice"},
                            name="protops-runner-RUN-7-3f2a9c", network="protops", uid=1000, gid=1000,
                            socket_gid=999)
    docker_client.containers.run(**spec.sdk_kwargs())      # local
    shlex.join(spec.docker_argv())                          # ssh: 'docker run -d --name … protops:latest runner --run RUN-7'

What every runner container gets:
- the Docker socket, and its group, so the runner starts models next to itself;
- your uid:gid;
- `protops.role=runner` and `protops.run=RUN-n` labels (`docker ps --filter label=protops.run=RUN-7`);
- the model network, so it reaches its models by name;
- `host.docker.internal` → the host, so a `localhost` URL means the machine, not the container;
- no storage mount and no database setting: files go through the API (K8);
- optionally a second env file on stdin (`stdin_env`, ssh): the run token, so it is in no command line;
- optionally the machine's Docker login (`docker_config`, cloud VMs): the runner pulls models through the host's Docker
  socket but with ITS OWN client config, so without this a private registry (ECR) refuses the pull.
"""

from dataclasses import dataclass

DOCKER_SOCKET = "/var/run/docker.sock"
HOST_ALIAS = "host.docker.internal"
DOCKER_CONFIG_IN_CONTAINER = "/root/.docker"   # where the Docker SDK in the runner looks for registry logins


@dataclass(frozen=True)
class RunnerContainer:
    """One runner container, ready for the Docker SDK (`sdk_kwargs`) or the docker CLI (`docker_argv`)."""

    image: str
    name: str
    command: list[str]
    environment: dict[str, str]
    network: str
    labels: dict[str, str]
    user: str
    group_add: list[str]
    socket_path: str = DOCKER_SOCKET
    stdin_env: bool = False                            # a second env file is read from stdin (`docker run` over ssh)
    docker_config: str | None = None                   # the host's ~/.docker, mounted read-only into the (root) runner

    def sdk_kwargs(self) -> dict:
        """Keyword arguments for `docker.from_env().containers.run`. (The SDK has no `--env-file`:
        a launcher using it passes every setting in `environment`.)"""
        volumes = {self.socket_path: {"bind": self.socket_path, "mode": "rw"}}
        if self.docker_config:
            volumes[self.docker_config] = {"bind": DOCKER_CONFIG_IN_CONTAINER, "mode": "ro"}
        return dict(image=self.image, command=self.command, detach=True, name=self.name,
                    environment=self.environment, volumes=volumes, network=self.network,
                    extra_hosts={HOST_ALIAS: "host-gateway"}, labels=self.labels, user=self.user,
                    group_add=self.group_add)

    def docker_argv(self, detach: bool = True) -> list[str]:
        """The same container as a `docker run -d …` command line (`detach=False`: in the foreground, for a
        job that lasts as long as its runner).

        Example:
            >>> spec.docker_argv()[:4]
            ['docker', 'run', '-d', '--name']
        """
        argv = ["docker", "run", *(["-d"] if detach else ["--rm"]), "--name", self.name, "--network", self.network,
                "--add-host", f"{HOST_ALIAS}:host-gateway", "--user", self.user,
                "-v", f"{self.socket_path}:{self.socket_path}"]
        if self.docker_config:
            argv += ["-v", f"{self.docker_config}:{DOCKER_CONFIG_IN_CONTAINER}:ro"]
        for group in self.group_add:
            argv += ["--group-add", group]
        for key, value in sorted(self.labels.items()):
            argv += ["--label", f"{key}={value}"]
        if self.stdin_env:   # secrets (the run token) arrive on stdin, so they are in no command line
            argv += ["--env-file", "/dev/stdin"]
        for key, value in sorted(self.environment.items()):
            argv += ["-e", f"{key}={value}"]
        return [*argv, self.image, *self.command]


def runner_container(image: str, run_hid: str, runner_args: list[str], environment: dict[str, str], *, name: str,
                     network: str, uid: int, gid: int, socket_gid: int, socket_path: str = DOCKER_SOCKET,
                     stdin_env: bool = False, docker_config: str | None = None) -> RunnerContainer:
    """The runner container for `run_hid`: `runner <runner_args>` in `image`, with `environment`
    (already the final settings) and the mounts, labels and identity every runner needs."""
    return RunnerContainer(
        image=image, name=name, command=["runner", *runner_args],
        environment={**environment, "PROTOPS_RUNNER_IMAGE": image},   # the runner reports it at registration
        network=network,
        labels={"protops.role": "runner", "protops.run": run_hid}, user=f"{uid}:{gid}", group_add=[str(socket_gid)],
        socket_path=socket_path, stdin_env=stdin_env, docker_config=docker_config,
    )
