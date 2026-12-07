"""The `local` launcher: a runner container on this machine.

    docker run -d protops:latest runner --run RUN-7 [--n-parallel K] …
        -v /var/run/docker.sock:/var/run/docker.sock   (so it can start models next to itself)
        --network protops                              (so it reaches them by name)
        -e RUNNER_HOST=<this machine>                  (all its runners share one host and its GPU leases)
        -e RUNNER_GPUS=… -e RUNNER_GPU_TYPE=…          (detected here: the container has no nvidia-smi)
        --add-host host.docker.internal:host-gateway   (localhost URLs typed on the laptop → the host)

The container itself is described by `container.runner_container`, shared with the `ssh`
launcher. Finished runner containers are kept, so `logs()` can show why one never came up; the
next `start` removes the finished ones.
"""

import os
import socket
import uuid

from protops_launchers.base import localhost_alias
from protops_launchers.container import DOCKER_SOCKET, HOST_ALIAS, runner_container
from protops_launchers.images import runner_image

DEFAULT_NETWORK = "protops"          # made by the launcher (not compose); its models join it too


def new_runner_name(run_hid: str) -> str:
    """A fresh runner container name: `protops-runner-RUN-7-3f2a9c` (one run can have several)."""
    return f"protops-runner-{run_hid}-{uuid.uuid4().hex[:6]}"


def _docker_client():
    import docker

    return docker.from_env()


class LocalLauncher:
    """Starts runners as containers on this machine's Docker.

    Example:
        >>> LocalLauncher().start("RUN-7", ["--run", "RUN-7"], {"PROTOPS_API_URL": "http://localhost:8000", "PROTOPS_API_TOKEN": "prt1.…", "PROTOPS_USER": "alice"})
        'protops-runner-RUN-7-3f2a9c'
    """

    name = "local"

    def __init__(self, client=None, image: str | None = None, network: str | None = None,
                 hostname: str | None = None, socket_path: str = DOCKER_SOCKET):
        self._client = client
        self.image = image or runner_image()   # PROTOPS_IMAGE, else this commit's pushed image, else protops:latest
        self.network = network or os.environ.get("PROTOPS_MODEL_NETWORK") or DEFAULT_NETWORK
        self._hostname = hostname or os.environ.get("RUNNER_HOST") or None   # compose sets it empty when unset
        self.socket_path = socket_path

    @property
    def hostname(self) -> str:
        """This machine's name for the runners it starts: `RUNNER_HOST`, else the name the Docker daemon says its
        machine has. (Not `socket.gethostname()` first: inside the API's container that is the container's id, and
        `run shell` could never match the host.)"""
        if self._hostname is None:
            try:
                self._hostname = self.client.info().get("Name") or socket.gethostname()
            except Exception:   # a daemon that doesn't answer fails later, with a clearer error
                self._hostname = socket.gethostname()
        return self._hostname

    @property
    def client(self):
        if self._client is None:
            self._client = _docker_client()
        return self._client

    def start(self, run_hid: str, runner_args: list[str], env: dict[str, str]) -> str:
        """Start a runner container for `run_hid`; returns its name (the launch ref)."""
        self._remove_finished()
        self._ensure_network()
        return self._start_one(run_hid, runner_args, env, new_runner_name(run_hid))

    def _start_one(self, run_hid: str, runner_args: list[str], env: dict[str, str], name: str) -> str:
        spec = runner_container(self.image, run_hid, runner_args, self._environment(env, name), name=name,
                                network=self.network, uid=os.getuid(), gid=os.getgid(),
                                socket_gid=os.stat(self.socket_path).st_gid, socket_path=self.socket_path)
        self.client.containers.run(**spec.sdk_kwargs())
        return name

    def stop(self, launch_ref: str) -> bool:
        """SIGTERM (the runner drains, then hands back what's left), then remove the container.
        False when this machine has no such container (gone already, or on another machine)."""
        container = self._get(launch_ref)
        if container is None:
            return False
        container.stop(timeout=30)
        container.remove(force=True)
        return True

    def alive(self, launch_ref: str) -> bool:
        container = self._get(launch_ref)
        if container is None:
            return False
        container.reload()
        return container.status in ("created", "running", "restarting")

    def shell_command(self, container: str) -> list[str]:
        """`docker exec -it <container>` with bash, or sh in an image without it.

        Example:
            >>> LocalLauncher().shell_command("protops-model-RUN-7-SHD-1")[:4]
            ['docker', 'exec', '-it', 'protops-model-RUN-7-SHD-1']
        """
        return ["docker", "exec", "-it", container, "sh", "-c", "command -v bash >/dev/null && exec bash || exec sh"]

    def logs(self, launch_ref: str) -> list[str]:
        container = self._get(launch_ref)
        return container.logs(tail=50).decode(errors="replace").splitlines() if container else []

    def _environment(self, env: dict[str, str], name: str) -> dict[str, str]:
        from protops_core.gpus import detect_gpus

        environment = {key: value for key, value in env.items() if value}
        # Inside its container a runner sees no nvidia-smi, so it would find no GPUs: tell it this
        # machine's GPUs and their type, detected out here (RUNNER_GPUS you set yourself wins).
        if "RUNNER_GPUS" not in environment:
            devices, gpu_type = detect_gpus()
            environment["RUNNER_GPUS"] = ",".join(devices) or "none"
            if gpu_type:
                environment.setdefault("RUNNER_GPU_TYPE", gpu_type)
        if "PROTOPS_API_URL" in environment:   # `localhost` typed on the laptop is the host, not the container
            environment["PROTOPS_API_URL"] = localhost_alias(environment["PROTOPS_API_URL"], HOST_ALIAS)
        environment.setdefault("RUNNER_HOST", self.hostname)  # this machine, unless the caller named it
        environment.update(PROTOPS_LAUNCHER=self.name, PROTOPS_LAUNCH_REF=name,
                           PROTOPS_MODEL_NETWORK=self.network, PROTOPS_LOCALHOST_ALIAS=HOST_ALIAS)
        return environment

    def _ensure_network(self) -> None:
        from docker.errors import NotFound

        try:
            self.client.networks.get(self.network)
        except NotFound:
            self.client.networks.create(self.network, driver="bridge")

    def _remove_finished(self) -> None:
        for container in self.client.containers.list(all=True, filters={"label": "protops.role=runner",
                                                                        "status": "exited"}):
            container.remove()

    def _get(self, launch_ref: str):
        from docker.errors import NotFound

        try:
            return self.client.containers.get(launch_ref)
        except NotFound:
            return None
